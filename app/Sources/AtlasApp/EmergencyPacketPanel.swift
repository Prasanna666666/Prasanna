import AppKit
import AtlasKit
import Darwin
import SwiftUI

struct EmergencyPacketPanel: View {
    private struct Draft: Identifiable {
        let id = UUID()
        let text: String
    }

    @State private var draft = ""
    @State private var review: Draft?
    @State private var generatedCode = ""
    @State private var enteredCode = ""
    @State private var opened = ""
    @State private var notice = ""
    @Environment(\.scenePhase) private var phase

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Make an encrypted copy of instructions you enter here. It won't grant access to Atlas, your devices, or your connected accounts.")
            TextEditor(text: $draft)
                .frame(minHeight: 105)
                .accessibilityLabel("Your emergency instructions")
            Button("Review emergency instructions…") {
                review = Draft(text: draft)
            }.disabled(!EmergencyPacket.accepts(draft))
            if !generatedCode.isEmpty {
                GroupBox("Keep this access code separately") {
                    VStack(alignment: .leading) {
                        Text(verbatim: generatedCode).textSelection(.enabled).font(.system(.body, design: .monospaced))
                        Text("Atlas cannot recover this code. Anyone with both the file and code can read or copy the instructions.")
                        Button("Hide access code") { generatedCode = "" }
                    }
                }
            }
            Divider()
            SecureField("Access code to open a packet", text: Binding(
                get: { enteredCode },
                set: { enteredCode = $0; opened = ""; notice = "" }
            ))
            Button("Choose an emergency packet…") { choosePacket() }
                .disabled(enteredCode.utf8.count != 44)
            if !opened.isEmpty {
                ScrollView {
                    Text(verbatim: opened).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 190)
                Button("Close instructions") { opened = "" }
            }
            if !notice.isEmpty { Text(notice).font(.caption) }
        }
        .sheet(item: $review) { captured in
            VStack(alignment: .leading, spacing: Space.md) {
                Text("Review the exact instructions").font(.headline)
                ScrollView {
                    Text(verbatim: captured.text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }.frame(minHeight: 100, maxHeight: 240)
                Text("Save the encrypted file yourself and give the code to your trusted person separately. Atlas sends nothing. A copy already handed over can't be recalled.")
                HStack {
                    Button("Cancel") { review = nil }.keyboardShortcut(.cancelAction)
                    Spacer()
                    Button("Save encrypted packet…") { save(captured) }
                }
            }.padding(Space.xl).frame(width: 475).atlasForegroundPrivacy(always: true)
        }
        .onChange(of: phase) { updated in if updated == .background { reset() } }
        .onDisappear { reset() }
    }

    private func reset() {
        review = nil
        draft = ""
        generatedCode = ""
        enteredCode = ""
        opened = ""
        notice = ""
    }

    private func save(_ captured: Draft) {
        generatedCode = ""
        notice = ""
        let panel = NSSavePanel()
        panel.nameFieldStringValue = "Atlas emergency instructions.atlasemergency"
        if panel.runModal() == .OK, let url = panel.url, review?.id == captured.id {
            do {
                let sealed = try EmergencyPacket.seal(captured.text)
                try sealed.packet.write(to: url, options: .withoutOverwriting)
                review = nil
                draft = ""
                generatedCode = sealed.code
                notice = "Encrypted packet saved. No one was contacted."
            } catch {
                review = nil
                notice = "Couldn't save the packet. Choose a new file name and try again."
            }
        }
    }

    private func choosePacket() {
        opened = ""
        notice = ""
        let code = enteredCode
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.resolvesAliases = false
        guard panel.runModal() == .OK, let url = panel.url, enteredCode == code else { return }
        let openedText = try? readPacket(url, code: code)
        enteredCode = ""
        if let openedText { opened = openedText }
        else { notice = "Couldn't open the packet. Check the file and its access code." }
    }

    private func readPacket(_ url: URL, code: String) throws -> String {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let fd = url.path.withCString { Darwin.open($0, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC) }
        guard fd >= 0 else { throw EmergencyPacket.Failure.invalid }
        let stream = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? stream.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG),
              (1...off_t(EmergencyPacket.maxPacketBytes)).contains(info.st_size) else {
            throw EmergencyPacket.Failure.invalid
        }
        let packet = try stream.read(upToCount: EmergencyPacket.maxPacketBytes + 1) ?? Data()
        guard packet.count == Int(info.st_size) else { throw EmergencyPacket.Failure.invalid }
        return try EmergencyPacket.open(packet, code: code)
    }
}
