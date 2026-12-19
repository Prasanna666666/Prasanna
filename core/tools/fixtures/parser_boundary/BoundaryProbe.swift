import Foundation

private let fixtureServiceName = "org.atlas.fixture.parser-boundary"
private let fixtureMarker: Int = 0x41

@objc(AtlasBoundaryFixtureProtocol)
protocol AtlasBoundaryFixtureProtocol {
    func attestOnly(withReply reply: @escaping (Int) -> Void)
}

#if FIXTURE_SERVICE
final class BoundaryProbe: NSObject, AtlasBoundaryFixtureProtocol {
    func attestOnly(withReply reply: @escaping (Int) -> Void) {
        reply(fixtureMarker)
    }
}

final class FixtureListenerDelegate: NSObject, NSXPCListenerDelegate {
    func listener(_ listener: NSXPCListener,
                  shouldAcceptNewConnection connection: NSXPCConnection) -> Bool {
        // No accepted peer until its exact designated signing requirement is reviewed.
        return false
    }
}

func makeUnstartedFixtureListener(delegate: FixtureListenerDelegate) -> NSXPCListener {
    let listener = NSXPCListener.service()
    listener.delegate = delegate
    return listener
}
#else
func makeUnstartedFixtureConnection() -> NSXPCConnection {
    let connection = NSXPCConnection(serviceName: fixtureServiceName)
    connection.remoteObjectInterface = NSXPCInterface(with: AtlasBoundaryFixtureProtocol.self)
    return connection
}
#endif

@main
private enum CompileOnlyBoundaryFixture {
    static func main() {} // No listener, connection, method or canary is run.
}
