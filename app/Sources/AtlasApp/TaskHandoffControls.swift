import AtlasKit
import SwiftUI

struct TaskHandoffControls: View {
    @ObservedObject var model: AppModel
    let taskID: String
    @State private var choosing = false
    @State private var busy = false
    @State private var notice: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Button("Continue on a paired phone…") { Task { await pickDevice() } }.disabled(busy)
                .accessibilityHint("Review which phone may read this question and its answer.")
            if let notice { Text(notice).font(TextStyle.caption) }
        }
        .confirmationDialog("Which phone can read this question?", isPresented: $choosing) {
            ForEach(model.devices.filter { !$0.revoked }) { device in
                Button(device.label + " · " + String(device.id.suffix(4))) { Task { await share(device) } }
            }
            Button("Remove phone access", role: .destructive) { Task { await revoke() } }
        } message: {
            Text("The chosen phone can follow this question and read its answer for 15 minutes. Only questions over allowed Documents and Mail can be handed off. No new question is run.")
        }
    }

    private func pickDevice() async {
        guard !busy else { return }
        busy = true
        await model.loadDevices()
        busy = false
        choosing = true
    }

    private func share(_ device: PairedDeviceAccess) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do {
            let expiry = try await model.shareTaskHandoff(taskID, device: device)
            notice = "Open Handoffs on " + device.label + " before " + expiry.formatted(date: .omitted, time: .shortened) + "."
        } catch { notice = "Atlas could not share this question. Check the phone pairing and the question’s source access." }
    }

    private func revoke() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do { try await model.revokeTaskHandoff(taskID); notice = "Phone access removed." }
        catch { notice = "Atlas could not confirm that phone access was removed." }
    }
}
