"""`python -m atlas_core.serve`: run one Core as a child process of the app that owns it.

The app starts this process and gives it a one-time bootstrap code over the child's STANDARD INPUT, a pipe only the two of them hold: never on the command line (visible to every
process of the user), never in the environment, never in a file, never in a log. The Core reads one line, validates its shape, closes standard input and builds itself; it prints
`READY` on standard output once the socket is bound, and stops on SIGTERM or SIGINT. With no code and no enrolled owner it exits without starting (fail closed).
"""

from __future__ import annotations

import argparse
import importlib
import ipaddress
import os
import re
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from .app import Core, CoreAlreadyRunning, CoreConfig, acquire_data_dir
from .contracts import type_names
from .egress import public_search_template
from .events import attach_event_log
from .host import HostOptions, HostUnavailable, KeychainLocked, LocalRuntimeUnavailable, NotKeyOwner
from .relay import Relay, RelayRefused, own_certificate, permitted_bind, relay_tls
from .transport import PrivateSocketUnavailable

CODE_SHAPE = re.compile(r"[A-Za-z0-9_-]{16,64}\Z")
FactoryT = Callable[[Path, Path, str | None, HostOptions], CoreConfig]
EXIT_REFUSED = 4
EXIT_BUSY = 5  # another Core owns this data folder
EXIT_SHUTDOWN_INCOMPLETE = (
    7  # work was still running when the Core had to stop: the stores were left as they were and the process ends (which releases the folder lock)
)
EXIT_NEEDS_SIGNIN = 6  # the Keychain would not give the store keys: the Mac has not been signed in to since it restarted
EXIT_NOT_KEY_OWNER = 8  # the account's store keys belong to another data folder: nothing was read or opened
EXIT_PRIVATE_SOCKET_UNAVAILABLE = 9


def _factory(spec: str, allow_custom: bool) -> FactoryT:
    if spec == "host":
        from .host import build_config

        return build_config
    if not allow_custom:
        raise SystemExit(EXIT_REFUSED)  # only the built-in production factory may be named unless the parent explicitly allows another (tests)
    module, _, name = spec.partition(":")
    factory: FactoryT = getattr(importlib.import_module(module), name)
    return factory


def _source(spec: str | None) -> tuple[str, Path] | None:
    if not spec:
        return None
    name, _, folder = spec.partition("=")
    return (name, Path(folder)) if name and folder else None


def read_code(stream: object) -> str | None:
    """The one line the parent wrote, or None if there is none or it does not have the shape of a code. Never echoed."""
    line = stream.readline().strip() if hasattr(stream, "readline") else ""
    return line if CODE_SHAPE.match(line) else None


MODEL_KEY_FILE = "model-signing.pub"  # in the data folder: the public half of the key that signed the installed models (scripts/get_model.py saves it)


def _model_key(args: argparse.Namespace) -> tuple[Path | None, bool]:
    """The key that must have signed a model, and whether a model may only run in the strict, deny-by-default worker. A key named on the command line is used
    as given. The key that the owner's own model set-up saved in the data folder always comes with the strict worker."""
    if args.manifest_pubkey:
        return Path(args.manifest_pubkey), args.require_strict_local_model
    saved = Path(args.data_dir) / MODEL_KEY_FILE
    if saved.is_symlink() or not saved.is_file():
        return None, args.require_strict_local_model
    return saved, not args.allow_signed_gguf


PHONE_FILE = "phone-address"  # in the data folder: the private HOST:PORT an iPhone reaches this Mac at (scripts/connect_iphone.command saves it)
SEARCH_FILE = "search-service"  # in the data folder: the owner's public search address, one https URL with {query} once; it is used only while Internet is on


def _saved_line(path: Path) -> str:
    try:
        return "" if path.is_symlink() else path.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def phone_address(data_dir: Path) -> str | None:
    """The private address the owner's iPhone uses, or None. A public or malformed address is ignored."""
    saved = _saved_line(data_dir / PHONE_FILE)
    host, _, port = saved.rpartition(":")
    return saved if port.isdigit() and permitted_bind(host) else None


def search_service(data_dir: Path) -> str | None:
    """The search address the owner saved, or None. A malformed one is ignored, so it can never stop the Core from starting."""
    try:
        return public_search_template(_saved_line(data_dir / SEARCH_FILE))
    except ValueError:
        return None


def _options(args: argparse.Namespace) -> HostOptions:
    """What the host is told about its sources and its own install, from the command line."""
    model_key, strict = _model_key(args)
    return HostOptions(
        _source(args.documents_source),
        _source(args.mail_source),
        model_key,
        update_root=Path(args.update_root) if args.update_root else None,
        update_pubkey=Path(args.update_pubkey) if args.update_pubkey else None,
        public_search_url=args.public_search_url or search_service(Path(args.data_dir)),
        running_release_version=args.running_release_version,
        allow_signed_gguf=args.allow_signed_gguf,
        document_ocr_helper=Path(args.document_ocr_helper) if args.document_ocr_helper else None,
        request_qualified_mail_review=args.qualified_mail_attachment_review,
        require_strict_local_model=strict,
        allow_metered_x_reads=args.allow_metered_x_reads,
        gmail_desktop_client=args.gmail_desktop_client,
        outlook_desktop_client=args.outlook_desktop_client,
        photos=_source(args.photos_source),
    )


def _stop_on_signal_or_orphaning() -> threading.Event:
    """Set by SIGTERM or SIGINT, or when the app that started this Core is gone (quit, crash, kill): the Core then stops at once instead of running on with no one to answer to."""
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    parent = os.getppid()

    def orphaned() -> None:
        while not stop.wait(0.5):
            if os.getppid() != parent:
                stop.set()

    threading.Thread(target=orphaned, daemon=True).start()
    return stop


def _start_relay(bind: str | None, socket_path: Path, certificate: str | None = None, key: str | None = None, identity_dir: Path | None = None) -> Relay | None:
    """The optional remote channel. A bind address that is not private is refused and the Core runs without it."""
    if not bind or (certificate is None) != (key is None):
        return None
    host, _, port = bind.rpartition(":")
    try:
        pinned = None
        if certificate is None and identity_dir is not None and permitted_bind(host) and not ipaddress.IPv4Address(host).is_loopback:
            made, made_key, pinned = own_certificate(identity_dir, host)  # never plaintext off this machine
            certificate, key = str(made), str(made_key)
        if certificate is not None and key is not None:
            context = relay_tls(Path(certificate), Path(key))
            relay = Relay(host, int(port), socket_path, tls=context)
        else:
            relay = Relay(host, int(port), socket_path)
        relay.pinned_sha256 = pinned
    except (RelayRefused, ValueError, OSError):
        return None
    relay.start()
    return relay


def _give_up(lock: int) -> None:
    """A start refused before the Core existed: release the folder lock. The lock FILE is deliberately left in place (it is empty and only names the folder's single owner): removing it would let one contender
    hold the old file while another holds a new one at the same path, and both would think they own the folder."""
    os.close(lock)


def _open_core(args: argparse.Namespace, code: str | None, options: HostOptions) -> Core | int:
    """Take the folder, build the config (keys, stores) and the Core. Returns the Core, or the exit status of a start that was refused before anything ran."""
    data_dir = Path(args.data_dir)
    try:
        lock = acquire_data_dir(data_dir)  # first: a start that will lose to another Core touches no Keychain item and opens no store
    except CoreAlreadyRunning:
        return EXIT_BUSY
    try:
        config = _factory(args.config_factory, args.allow_custom_factory)(data_dir, Path(args.socket), code, options)
    except HostUnavailable as refused:
        _give_up(lock)
        if isinstance(refused, LocalRuntimeUnavailable):
            print(f"Local model setup refused: {refused}.", file=sys.stderr, flush=True)
        # no key provisioned, nothing opened, bound or written (only the empty lock file exists); each refusal has its own exit status
        return EXIT_NEEDS_SIGNIN if isinstance(refused, KeychainLocked) else EXIT_NOT_KEY_OWNER if isinstance(refused, NotKeyOwner) else EXIT_REFUSED
    except BaseException:
        _give_up(lock)  # any other failure of the factory: the lock is released, never leaked to a process that goes on running
        raise
    config.data_dir_lock = lock
    try:
        return Core(config)
    except ValueError:
        return EXIT_REFUSED  # no owner enrolled and no usable code: it does not start
    except CoreAlreadyRunning:
        return EXIT_BUSY  # a live Core has this folder: this one touches nothing


def _run_server(args: argparse.Namespace) -> int:
    code = read_code(sys.stdin)
    sys.stdin.close()
    options = _options(args)
    opened = _open_core(args, code, options)
    if isinstance(opened, int):
        return opened
    core = opened
    try:
        attach_event_log(Path(args.data_dir))  # only the Core that owns the folder writes its event log there (after the lock is taken)
    except OSError:
        print("Event log unavailable; the Core runs without its file log.", file=sys.stderr, flush=True)
    type_names("1.1")  # build the 1.1 contract (some seconds, once) before READY, so the first page after a start is not timed out by its client
    try:
        core.start()
    except PrivateSocketUnavailable:
        return EXIT_PRIVATE_SOCKET_UNAVAILABLE if core.close() else EXIT_SHUTDOWN_INCOMPLETE
    relay = _start_relay(
        args.relay_bind or phone_address(Path(args.data_dir)), Path(args.socket), args.relay_tls_certificate, args.relay_tls_key, Path(args.data_dir)
    )
    if relay is not None and relay.pinned_sha256 is not None and core.device_operations is not None:
        core.device_operations.relay_certificate_sha256 = relay.pinned_sha256  # carried in each pairing offer
    if args.relay_bind and relay is None:
        print("Private relay unavailable; local Atlas is still available.", file=sys.stderr, flush=True)
    stop = _stop_on_signal_or_orphaning()
    print("READY", flush=True)
    stop.wait()
    if relay is not None:
        relay.close()
    return 0 if core.close() else EXIT_SHUTDOWN_INCOMPLETE


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--socket", required=True)
    parser.add_argument(
        "--documents-source", help="NAME=FOLDER: the folder designated for the documents source type (NAME is a source type of the policy rules)"
    )
    parser.add_argument("--mail-source", help="NAME=FOLDER: the Apple Mail folder for the mail source type")
    parser.add_argument("--photos-source", help="NAME=FOLDER: the photos folder (metadata index only)")
    parser.add_argument("--manifest-pubkey", help="the installed public key (32 raw bytes) that signed the model manifest")
    parser.add_argument("--update-root", help="the folder that holds the app's own versions (versions/, current, previous)")
    parser.add_argument("--update-pubkey", help="the installed public key (32 raw bytes) that signs releases")
    parser.add_argument("--running-release-version", help="the packaged app's version, used as an update floor")
    parser.add_argument("--require-strict-local-model", action="store_true", help="require the signed release local worker’s default-deny launcher")
    parser.add_argument("--allow-metered-x-reads", action="store_true", help="allow explicit owner-reviewed X API reads; never enabled by default")
    parser.add_argument("--gmail-desktop-client", help="registered public Google desktop OAuth application ID; no secret")
    parser.add_argument("--outlook-desktop-client", help="registered public Microsoft desktop OAuth application ID; no secret")
    parser.add_argument("--qualified-mail-attachment-review", action="store_true", help="permit only an independently qualified bundled Mail review package")
    parser.add_argument("--document-ocr-helper", help="explicitly enable the qualified bundled document OCR worker")
    parser.add_argument(
        "--allow-signed-gguf", action="store_true", help="optionally admit a signed text-only GGUF on an owner-managed local host; off for the packaged app"
    )

    parser.add_argument(
        "--relay-bind",
        help="HOST:PORT on a private or VPN address where a paired phone may reach the Core (off by default; a public address is refused; a non-loopback address is TLS only)",
    )
    parser.add_argument(
        "--relay-tls-certificate",
        help="owner-provided PEM certificate chain for the private relay (without it, a non-loopback --relay-bind uses Atlas's own certificate, pinned at pairing)",
    )
    parser.add_argument("--relay-tls-key", help="owner-only PEM private key for the private relay; must accompany the certificate")
    parser.add_argument(
        "--public-search-url", help="explicit credential-free HTTPS endpoint with exactly one query parameter containing {query}; off by default"
    )
    parser.add_argument("--config-factory", default="host")
    parser.add_argument("--allow-custom-factory", action="store_true")
    return _run_server(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
