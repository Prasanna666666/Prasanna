import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

private enum OfflineTripExportFormat {
    static var calendarType: UTType { UTType(filenameExtension: "ics") ?? .data }
}

struct OfflineTripSummarySheet: View {
    private struct TextExport: FileDocument {
        static var readableContentTypes: [UTType] { [.plainText, OfflineTripExportFormat.calendarType] }
        let content: String
        init(_ text: String) { content = text }
        init(configuration: ReadConfiguration) throws {
            throw CocoaError(.fileReadUnsupportedScheme)
        }
        func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
            FileWrapper(regularFileWithContents: Data(content.utf8))
        }
    }

    let trip: OwnRecord
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var includePacking = false
    @State private var includeCalendarTitle = false
    @State private var isCalendarFile = false
    @State private var document: TextExport?
    @State private var exporting = false
    @State private var result: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Offline trip plan", subtitle: "Review the exact plain-text copy before saving. Booking references and notes aren’t included.")
            if scenePhase == .active {
                Toggle("Include my packing checklist", isOn: $includePacking).disabled(exporting)
                if let text = OfflineTripSummary.render(trip, includePacking: includePacking) {
                    ScrollView {
                        Text(text).font(.body.monospaced()).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 320)
                    if let result { Text(result).font(.caption) }
                    Button("Save text copy…") {
                        isCalendarFile = false
                        document = TextExport(text)
                        result = nil
                        exporting = true
                    }.disabled(exporting || scenePhase != .active)
                    DisclosureGroup("Calendar file") {
                        Text("Saves only the planned times. The entry is tentative, doesn’t block your calendar and isn’t imported automatically.")
                        Toggle("Include the trip title", isOn: $includeCalendarTitle).disabled(exporting)
                        Button("Save calendar file…") {
                            guard let file = OfflineTripSummary.calendarFile(trip, includeTitle: includeCalendarTitle) else { return }
                            isCalendarFile = true
                            result = nil
                            document = TextExport(file)
                            exporting = true
                        }.disabled(exporting || scenePhase != .active)
                    }
                } else {
                    StateNotice(text: "A planned trip needs a valid start and, if entered, an end after it before Atlas can make a copy.", style: .info)
                }
            } else {
                StateNotice(text: "The private trip preview is hidden while Atlas is inactive.")
            }
            Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
        }.padding(Space.xl).frame(minWidth: 560)
        .fileExporter(isPresented: $exporting, document: document, contentType: isCalendarFile ? OfflineTripExportFormat.calendarType : .plainText,
                      defaultFilename: isCalendarFile ? "Atlas trip.ics" : "Atlas trip plan") { outcome in
            document = nil
            switch outcome {
            case .success: result = isCalendarFile ? "Saved a calendar file. It hasn’t been imported." : "Saved a plain-text copy to the location you chose."
            case .failure: result = "Atlas couldn’t confirm the file was saved."
            }
        }
        .onChange(of: includePacking) { _, _ in result = nil }
        .onChange(of: scenePhase) { _, phase in if phase == .background { dismiss() } }
        .onDisappear { document = nil; includePacking = false; includeCalendarTitle = false; result = nil }
    }
}
