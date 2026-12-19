import AppKit
import AtlasKit
import SwiftUI

/// Maps the canonical tokens (`AtlasKit/Tokens.swift`) to SwiftUI. Views take every colour, spacing and size from here; no view carries a literal value.
extension Color {
    init(_ rgb: RGB) { self.init(red: rgb.red / 255, green: rgb.green / 255, blue: rgb.blue / 255) }
}

struct Theme {
    let colors: SemanticColors

    init(_ scheme: ColorScheme, contrast: ColorSchemeContrast) {
        colors = Tokens.colors(scheme == .dark ? .dark : .light, increasedContrast: contrast == .increased)
    }

    var background: Color { Color(colors.background) }
    var surface: Color { Color(colors.surface) }
    var separator: Color { Color(colors.separator) }
    var textPrimary: Color { Color(colors.textPrimary) }
    var textSecondary: Color { Color(colors.textSecondary) }
    var textMuted: Color { Color(colors.textMuted) }
    var accent: Color { Color(colors.accent) }
    var onAccent: Color { Color(colors.onAccent) }
    var success: Color { Color(colors.success) }
    var warning: Color { Color(colors.warning) }
    var destructive: Color { Color(colors.destructive) }
}

enum Space {
    static let xs = CGFloat(Tokens.Space.xs), sm = CGFloat(Tokens.Space.sm), md = CGFloat(Tokens.Space.md), lg = CGFloat(Tokens.Space.lg), xl = CGFloat(Tokens.Space.xl), xxl = CGFloat(Tokens.Space.xxl)
}

enum Radius {
    static let small = CGFloat(Tokens.Radius.small), medium = CGFloat(Tokens.Radius.medium)
}

enum Metrics {
    static let readingWidth = CGFloat(Tokens.Size.readingWidth)
    static let sidebarWidth = CGFloat(Tokens.Size.sidebarWidth)
    static let inspectorWidth = CGFloat(Tokens.Size.inspectorWidth)
    static let minimumHit = CGFloat(Tokens.Size.minimumHit)
}

/// Text styles: system fonts that scale with the user's text size (never fixed heights).
enum TextStyle {
    static let title = Font.title2.weight(.semibold)
    static let headline = Font.headline
    static let body = Font.body
    static let secondary = Font.callout
    static let caption = Font.footnote
    /// The first-run screen's two introductory sentences: large text (22 pt, medium weight) rather than 13 pt body. The hosted audit runs on a
    /// 1x (non-Retina) display, where 13 pt regular strokes are about one pixel wide and mostly anti-aliased grey (run 46224736983: only about
    /// 12% of the paragraph's glyph pixels reached the full text colour in Light, and the audit flagged it in both appearances while the
    /// 26 pt title beside it, at the same colours, passed). At this size the strokes are solid even at 1x and the text is judged as large text.
    static let intro = Font.title.weight(.medium)
}

/// The short, purposeful transition: none when the system asks for Reduce Motion.
struct MotionModifier: ViewModifier {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    let value: AnyHashable

    func body(content: Content) -> some View {
        let animation: Animation? = reduceMotion ? nil : .easeInOut(duration: Tokens.Motion.standard)
        return content.animation(animation, value: value)
    }
}

extension View {
    func atlasMotion<V: Hashable>(_ value: V) -> some View { modifier(MotionModifier(value: AnyHashable(value))) }

    /// One reading column: a comfortable maximum line length, centred.
    func readingColumn() -> some View { frame(maxWidth: Metrics.readingWidth, alignment: .leading).frame(maxWidth: .infinity) }
}

/// Keep actions in their reading order when a narrow pane or a large system font no longer fits a row.
struct AdaptiveControlRow<Content: View>: View {
    @Environment(\.dynamicTypeSize) private var textSize
    @ViewBuilder var content: () -> Content

    var body: some View {
        if textSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: Space.sm, content: content)
        } else {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: Space.sm, content: content)
                VStack(alignment: .leading, spacing: Space.sm, content: content)
            }
        }
    }
}

/// Only the local foreground can disclose a protected presentation to the screen or accessibility tree.
struct ForegroundPrivacyCover: ViewModifier {
    static let preferenceKey = "atlas-hide-inactive-mac-content"
    @AppStorage(ForegroundPrivacyCover.preferenceKey) private var ownerEnabled = true
    @Environment(\.scenePhase) private var scenePhase
    @State private var appActive = false
    let alwaysProtect: Bool

    func body(content: Content) -> some View {
        let hidden = (alwaysProtect || ownerEnabled) && (!appActive || scenePhase == .background)
        content
            .opacity(hidden ? 0 : 1)
            .accessibilityHidden(hidden)
            .allowsHitTesting(!hidden)
            .disabled(hidden)
            .overlay {
                if hidden {
                    ZStack {
                        Color(nsColor: .windowBackgroundColor).ignoresSafeArea()
                        Label("Atlas is hidden while inactive", systemImage: "lock")
                            .padding(Space.md)
                    }
                }
            }
            .onAppear { appActive = NSApplication.shared.isActive }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.willResignActiveNotification)) { _ in
                appActive = false
            }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                appActive = true
            }
    }
}

extension View {
    func atlasForegroundPrivacy(always: Bool = false) -> some View {
        modifier(ForegroundPrivacyCover(alwaysProtect: always))
    }
}
