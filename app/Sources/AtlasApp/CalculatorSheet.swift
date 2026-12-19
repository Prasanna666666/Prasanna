import AtlasKit
import SwiftUI

@MainActor
struct CalculatorSheet: View {
    let calculate: @MainActor (CalculationMode, [String]) async throws -> CalculationDetail
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @State private var mode: CalculationMode = .arithmetic
    @State private var inputs = Array(repeating: "", count: 5)
    @State private var result: CalculationDetail?
    @State private var errorMessage: String?
    @State private var request: UUID?

    private var args: [String] { inputs.prefix(mode.fields.count).map { $0.trimmingCharacters(in: .whitespacesAndNewlines) } }
    private var ready: Bool { request == nil && !args.contains(where: \.isEmpty) }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Calculator", subtitle: "Exact calculations on this Mac, without a model.")
            Picker("Calculation", selection: $mode) {
                ForEach(CalculationMode.allCases) { choice in Text(choice.title).tag(choice) }
            }
            ScrollView {
                VStack(alignment: .leading, spacing: Space.md) {
                    if let guidance = mode.guidance { Text(guidance).font(TextStyle.caption) }
                    ForEach(mode.fields.indices, id: \.self) { i in
                        TextField(mode.fields[i], text: $inputs[i])
                            .textFieldStyle(.roundedBorder)
                    }
                    if let errorMessage { StateNotice(text: errorMessage, style: .problem) }
                    if let result { answer(result).textSelection(.enabled) }
                }
            }.frame(maxHeight: 420)
            HStack {
                Button("Close") { dismiss() }.keyboardShortcut(.cancelAction)
                Spacer()
                if request != nil { ProgressView().controlSize(.small).accessibilityLabel("Calculating") }
                Button("Calculate") { Task { await submit() } }
                    .keyboardShortcut(.defaultAction)
                    .disabled(!ready)
            }
        }
        .padding(Space.xl)
        .frame(minWidth: 420, idealHeight: 370)
        .onChange(of: mode) { _, _ in inputs = Array(repeating: "", count: 5); clearResult() }
        .onChange(of: inputs) { _, _ in clearResult() }
        .onChange(of: phase) { _, state in if state != .active { inputs = Array(repeating: "", count: 5); clearResult() } }
        .onDisappear { clearResult() }
    }

    private func answer(_ result: CalculationDetail) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            amount(result.isFraction ? "Exact fraction" : "Exact result", result.exactValue, unit: result.unit)
            if let approximate = result.approximate { amount("Approximate decimal", approximate, unit: result.unit) }
            Text(result.basis).font(TextStyle.caption)
        }
    }

    private func amount(_ label: String, _ value: String, unit: String?) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text(label).font(TextStyle.secondary)
            Text(verbatim: value + (unit.map { " " + $0 } ?? "")).font(TextStyle.body).monospacedDigit()
                .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
    }

    private func clearResult() {
        request = nil
        result = nil
        errorMessage = nil
    }

    private func submit() async {
        guard ready, phase == .active else { return }
        let token = UUID(), sentMode = mode, sentArgs = args
        clearResult()
        request = token
        defer { if request == token { request = nil } }
        do {
            let response = try await calculate(sentMode, sentArgs)
            guard request == token, mode == sentMode, args == sentArgs, phase == .active, !Task.isCancelled else { return }
            result = response
        } catch {
            if request == token, phase == .active { errorMessage = "Atlas couldn’t calculate this. Check the values and the format shown above." }
        }
    }
}
