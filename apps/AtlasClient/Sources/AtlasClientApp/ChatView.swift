import SwiftUI

struct ChatView: View {
    @EnvironmentObject private var model: AppModel
    @State private var question = ""
    @State private var includeMail = false

    var body: some View {
        VStack {
            ScrollView {
                if let turn = model.turn {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(turn.question).font(.headline)
                        Text(turn.state).font(.caption)
                        Text(turn.answer).textSelection(.enabled)
                        ForEach(turn.quotes, id: \.self) { Text("“\($0)”").font(.footnote).italic() }
                        if turn.taskID != nil && !turn.finished { Button("Stop") { Task { await model.cancel() } } }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding()
                }
            }
            Toggle("Also search mail", isOn: $includeMail).padding(.horizontal)
            HStack {
                TextField("Ask your Atlas", text: $question)
                Button("Ask") {
                    let text = question
                    question = ""
                    Task { await model.ask(text, includeMail: includeMail) }
                }
                .disabled(question.isEmpty || model.link != .connected)
            }
            .padding()
        }
    }
}
