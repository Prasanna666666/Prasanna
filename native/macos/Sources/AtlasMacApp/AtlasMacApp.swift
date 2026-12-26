import AtlasMacUI
import SwiftUI

@main
struct AtlasMacApplication: App {
    var body: some Scene {
        WindowGroup {
            // The release host must supply its verified owner Core connection.
            // No demo service, new socket, fallback model or enrolment is used.
            AtlasMacRoot(connection: nil)
        }.defaultSize(width: 1080, height: 760)
    }
}
