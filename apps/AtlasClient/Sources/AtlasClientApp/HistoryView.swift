import SwiftUI

struct HistoryView: View {
    @EnvironmentObject private var model: AppModel
    @State private var query = ""

    var body: some View {
        List {
            if model.isOwner {
                TextField("Search past questions", text: $query)
                    .onSubmit { Task { await model.loadHistory(query) } }
                Text("Share works for questions asked on this Mac; the Core refuses it for a question a device asked.").font(.caption)
                ForEach(model.history) { row in
                    HStack {
                        Button(row.title + " — " + row.detail) { Task { await model.follow(row.id, question: row.title) } }
                        Spacer()
                        Menu("Share") {
                            ForEach(model.devices.filter { $0.detail != "removed" }) { device in
                                Button(device.title) { Task { await model.share(row.id, with: device.id) } }
                            }
                        }
                    }
                }
            } else {
                Text("This device sees the questions it asked and those the owner shared with it.")
                ForEach(model.ownTasks) { task in
                    Button(task.question) { Task { await model.follow(task.id, question: task.question) } }
                }
                ForEach(model.shared) { row in
                    Button(row.title + " — " + row.detail) { Task { await model.openShared(row) } }
                }
            }
        }
        .task(id: model.link) { if model.link == .connected { await model.loadHistory(query) } }
    }
}
