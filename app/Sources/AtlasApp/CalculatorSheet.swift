import AtlasKit
import SwiftUI

@MainActor
struct CalculatorSheet: View {
    let calculate: @MainActor (String) async throws -> Calculation
    @Environment(\.dismiss) private var dismiss
    @State private var expression = ""
    @State private var result: Calculation?
    @State private var errorMessage: String?
    @State private var busy = false

    private var input: String { expression.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            Text("Calculator").font(TextStyle.title).accessibilityAddTraits(.isHeader)
            TextField("Expression, for example (12 + 3) / 4", text: $expression)
                .textFieldStyle(.roundedBorder)
                .disabled(busy)
                .onChange(of: expression) { _, _ in result = nil; errorMessage = nil }
            if let errorMessage { StateNotice(text: errorMessage, style: .problem) }
            if let result { answer(result).textSelection(.enabled) }
            HStack {
                Button("Close") { dismiss() }.keyboardShortcut(.cancelAction)
                Spacer()
                if busy { ProgressView().controlSize(.small).accessibilityLabel("Calculating") }
                Button("Calculate") { Task { await submit() } }
                    .keyboardShortcut(.defaultAction)
                    .disabled(input.isEmpty || busy)
            }
        }
        .padding(Space.xl)
        .frame(minWidth: 420)
    }

    @ViewBuilder
    private func answer(_ result: Calculation) -> some View {
        switch result {
        case .exact(let value):
            amount("Exact result", value)
        case .fraction(let value, let approximate):
            amount("Exact fraction", value)
            amount("Approximate decimal", approximate)
        }
    }

    private func amount(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text(label).font(TextStyle.secondary)
            Text(value).font(TextStyle.body).monospacedDigit()
        }
        .accessibilityElement(children: .combine)
    }

    private func submit() async {
        guard !busy, !input.isEmpty else { return }
        busy = true
        result = nil
        errorMessage = nil
        defer { busy = false }
        do { result = try await calculate(input) }
        catch { errorMessage = (error as? AtlasError)?.message ?? "Atlas could not calculate this expression." }
    }
}
