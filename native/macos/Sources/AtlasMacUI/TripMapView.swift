import AtlasMacClient
import MapKit
import SwiftUI

/// The trips map: one large map with a marker per pin. Tapping a marker shows its title and detail under the map.
/// The pins are the Core's; this view places them and computes nothing about them.
@MainActor
struct TripMapView: View {
    let pins: [MapPin]
    @State private var selection: String?
    @State private var position: MapCameraPosition = .automatic

    var body: some View {
        if pins.isEmpty {
            EmptyView()
        } else {
            VStack(alignment: .leading, spacing: 14) {
                Map(position: $position, selection: $selection) {
                    ForEach(pins) { pin in
                        Marker(pin.title, coordinate: CLLocationCoordinate2D(latitude: pin.latitude, longitude: pin.longitude))
                            .tint(AtlasStyle.accent)
                            .tag(pin.id)
                    }
                }
                .mapStyle(.standard)
                .frame(maxWidth: .infinity, minHeight: 420)
                .clipShape(RoundedRectangle(cornerRadius: 14))
                if let pin = pins.first(where: { $0.id == selection }) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(pin.title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                        if !pin.detail.isEmpty {
                            Text(pin.detail).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
    }
}
