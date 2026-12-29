import CoreImage.CIFilterBuiltins
import SwiftUI

struct DevicesView: View {
    @EnvironmentObject private var model: AppModel
    @State private var address = "https://"

    private func code(_ text: String) -> Image? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        guard let output = filter.outputImage, let image = CIContext().createCGImage(output, from: output.extent) else { return nil }
        return Image(decorative: image, scale: 1)
    }

    var body: some View {
        List {
            if model.isOwner {
                Section("Pair a new device") {
                    TextField("This Mac's Tailscale address and relay port", text: $address).autocorrectionDisabled()
                    Button("Make invite") { Task { await model.makeInvite(address: address) } }
                    if let invite = model.invite {
                        Text(invite).textSelection(.enabled)
                        code(invite)?.interpolation(.none).resizable().scaledToFit().frame(maxWidth: 240)
                    }
                }
                Section("Enrolled devices") {
                    ForEach(model.devices) { device in
                        HStack {
                            VStack(alignment: .leading) {
                                Text(device.title)
                                Text(device.detail).font(.caption)
                            }
                            Spacer()
                            if device.detail != "removed" {
                                Button("Remove", role: .destructive) { Task { await model.revoke(device.id) } }
                            }
                        }
                    }
                }
            }
            Section("This device") {
                Text(model.enrolment?.clientID ?? "")
                Button("Forget the home Atlas on this device", role: .destructive) { model.forget() }
            }
        }
        .task(id: model.link) { if model.link == .connected { await model.loadDevices() } }
    }
}
