import AppKit
import AVFoundation
import AtlasKit
import Photos
import UniformTypeIdentifiers

enum LocalPhotoPreview {
    static var allowed: Bool {
        let status = PHPhotoLibrary.authorizationStatus(for: .readWrite)
        return status == .authorized || status == .limited
    }

    static var allowsTopicPersistence: Bool { PHPhotoLibrary.authorizationStatus(for: .readWrite) == .authorized }

    /// Resolve within a bounded snapshot; never send native identifiers or image data to Core.
    static func image(for row: PhotoTimeline.Row, fullSize: Bool, unadjusted: Bool = false) -> NSImage? {
        guard allowed, !Task.isCancelled else { return nil }
        guard let match = matchingAsset(row) else { return nil }
        return image(for: match, fullSize: fullSize, unadjusted: unadjusted)
    }

    private static func image(for match: PHAsset, fullSize: Bool, unadjusted: Bool = false) -> NSImage? {
        guard !unadjusted || (match.mediaType == .image && !fullSize) else { return nil }
        if fullSize || unadjusted {
            let width = match.pixelWidth, height = match.pixelHeight
            guard match.mediaType == .image, width > 0, height > 0, width <= 24_000_000 / height else { return nil }
        }
        let request = PHImageRequestOptions()
        request.isNetworkAccessAllowed = false
        request.isSynchronous = true  // This method is always called off the main thread.
        request.version = unadjusted ? .unadjusted : .current
        request.resizeMode = fullSize ? .none : .exact
        let target = fullSize ? PHImageManagerMaximumSize : CGSize(width: 720, height: 720)
        var image: NSImage?
        PHImageManager.default().requestImage(for: match, targetSize: target,
                                              contentMode: .aspectFit, options: request) { result, info in
            guard info?[PHImageErrorKey] == nil, (info?[PHImageCancelledKey] as? Bool) != true,
                  (info?[PHImageResultIsDegradedKey] as? Bool) != true else { return }
            if fullSize || unadjusted, let reps = result?.representations {
                guard !reps.isEmpty, reps.allSatisfy({ rep in
                    rep.pixelsWide > 0 && rep.pixelsHigh > 0 && rep.pixelsWide <= 24_000_000 / rep.pixelsHigh
                }) else { return }
            }
            image = result
        }
        return allowed && !Task.isCancelled ? image : nil
    }

    struct OriginalPhoto: Sendable {
        let data: Data
        let typeIdentifier: String
    }

    /// An opt-in exact original for one photo, without a network download, editing or transcoding.
    static func original(for row: PhotoTimeline.Row) -> OriginalPhoto? {
        guard row.kind == "photo", let asset = matchingAsset(row),
              !asset.mediaSubtypes.contains(.photoLive), asset.pixelWidth > 0, asset.pixelHeight > 0,
              asset.pixelWidth <= 48_000_000 / asset.pixelHeight else { return nil }
        let options = PHImageRequestOptions()
        options.isNetworkAccessAllowed = false
        options.isSynchronous = true
        options.version = .original
        options.deliveryMode = .highQualityFormat
        var original: OriginalPhoto?
        PHImageManager.default().requestImageDataAndOrientation(for: asset, options: options) { data, identifier, _, info in
            guard info?[PHImageErrorKey] == nil, (info?[PHImageCancelledKey] as? Bool) != true,
                  (info?[PHImageResultIsInCloudKey] as? Bool) != true, (info?[PHImageResultIsDegradedKey] as? Bool) != true,
                  let data, !data.isEmpty, data.count <= 64_000_000, let identifier,
                  let type = UTType(identifier), type.conforms(to: .image), type.preferredFilenameExtension != nil
            else { return }
            original = OriginalPhoto(data: data, typeIdentifier: identifier)
        }
        guard allowed, !Task.isCancelled, matchingAsset(row) != nil else { return nil }
        return original
    }

    static func videoURL(for row: PhotoTimeline.Row) async -> URL? {
        guard row.kind == "video", let asset = matchingAsset(row) else { return nil }
        let local = AsyncStream<URL>(bufferingPolicy: .bufferingNewest(1)) { continuation in
            let options = PHVideoRequestOptions()
            options.isNetworkAccessAllowed = false
            options.deliveryMode = .highQualityFormat
            let manager = PHImageManager.default()
            let id = manager.requestAVAsset(forVideo: asset, options: options) { candidate, _, info in
                defer { continuation.finish() }
                guard info?[PHImageErrorKey] == nil, (info?[PHImageCancelledKey] as? Bool) != true,
                      let url = (candidate as? AVURLAsset)?.url, url.isFileURL,
                      ["mov", "mp4", "m4v"].contains(url.pathExtension.lowercased()) else { return }
                continuation.yield(url)
            }
            continuation.onTermination = { @Sendable end in
                if case .cancelled = end { manager.cancelImageRequest(id) }
            }
        }
        let result = await withTaskGroup(of: URL?.self) { group in
            group.addTask {
                var iterator = local.makeAsyncIterator()
                return await iterator.next()
            }
            group.addTask {
                try? await Task.sleep(for: .seconds(8))
                return nil
            }
            defer { group.cancelAll() }
            return await group.next() ?? nil
        }
        return allowed && !Task.isCancelled ? result : nil
    }

    private static let maximumIdentityCandidates = 2_000

    private static func matchingAsset(_ row: PhotoTimeline.Row) -> PHAsset? {
        guard allowed, !Task.isCancelled else { return nil }
        let options = PHFetchOptions()
        let media: PHAssetMediaType = row.kind == "video" ? .video : .image
        let bounds = PhotoTimeline.identityWindow(for: row)
        // Target exactly the UTC second carried by the signed row; never sample the newest assets first.
        options.predicate = NSPredicate(
            format: "creationDate >= %@ AND creationDate < %@ AND mediaType == %@ AND favorite == %@",
            bounds.lowerBound as NSDate, bounds.upperBound as NSDate, NSNumber(value: media.rawValue), NSNumber(value: row.favourite)
        )
        options.fetchLimit = maximumIdentityCandidates + 1
        let assets = PHAsset.fetchAssets(with: options)
        // Never open a partial candidate set where an opaque-ID collision could have been missed.
        guard assets.count <= maximumIdentityCandidates else { return nil }
        var match: PHAsset?
        for index in 0..<assets.count {
            guard !Task.isCancelled else { return nil }
            let asset = assets.object(at: index)
            guard PhotoTimeline.previewID(localIdentifier: asset.localIdentifier) == row.id else { continue }
            guard match == nil, compatible(asset, with: row) else { return nil }
            match = asset
        }
        return allowed && !Task.isCancelled ? match : nil
    }

    static func topics(for row: PhotoTimeline.Row) throws -> [IngredientPhoto.VisualTopic]? {
        guard row.kind == "photo", let image = image(for: row, fullSize: false),
              let bitmap = image.cgImage(forProposedRect: nil, context: nil, hints: nil),
              bitmap.width <= 720, bitmap.height <= 720, allowed else { return nil }
        let topics = try IngredientPhoto.visualTopics(bitmap)
        return allowed && !Task.isCancelled ? topics : nil
    }

    struct ArchiveMatch: Sendable {
        let row: PhotoTimeline.Row
        let label: String
    }

    struct ArchiveReport: Sendable {
        let total: Int
        let checked: Int
        let indexAvailable: Bool
        let reused: Int
        let indexed: Int
        let cacheSkipped: Int
        let matches: [ArchiveMatch]
        let witness: ArchiveWitness
    }

    final class ArchiveWitness: NSObject, PHPhotoLibraryChangeObserver, @unchecked Sendable {
        private let lock = NSLock()
        private var valid = true
        private var registered = true

        override init() {
            super.init()
            PHPhotoLibrary.shared().register(self)
        }

        deinit { stop() }

        func stop() {
            lock.lock()
            let wasRegistered = registered
            registered = false
            valid = false
            lock.unlock()
            if wasRegistered { PHPhotoLibrary.shared().unregisterChangeObserver(self) }
        }

        func photoLibraryDidChange(_ changeInstance: PHChange) {
            lock.lock()
            valid = false
            lock.unlock()
        }

        var unchanged: Bool {
            lock.lock()
            defer { lock.unlock() }
            return valid
        }
    }

    /// PhotoKit keeps an enumerable library snapshot, not an array of decoded photos.
    /// No pixel request permits networking or happens before the owner explicitly starts this search.
    static func searchArchive(
        month: String, favourites: Bool, wanted: PhotoTopicQuery, cache: PhotoArchiveTopicCache.Ticket?,
        authorized: @escaping @Sendable () async -> Bool,
        progress: @escaping @Sendable (Int, Int) async -> Void
    ) async throws -> ArchiveReport {
        guard allowed, await authorized() else { throw AtlasError.core(code: "source_denied") }
        let witness = ArchiveWitness()
        var delivered = false
        defer { if !delivered { witness.stop() } }
        let assets = try archiveAssets(month: month, favourites: favourites)
        var matches: [ArchiveMatch] = []
        var matchedIDs = Set<String>()
        var seenIDs = Set<String>()
        var checked = 0
        var reused = 0
        var indexed = 0
        var cacheSkipped = 0
        for index in 0..<assets.count {
            try Task.checkCancellation()
            guard allowed, witness.unchanged, await authorized() else { throw AtlasError.core(code: "source_denied") }
            let asset = assets.object(at: index)
            if let row = archiveRow(asset) {
                if cache != nil { seenIDs.insert(row.id) }
                let stamp = archiveStamp(asset)
                let labels: [String]?
                if let cache, let stamp, let cached = await PhotoArchiveTopicCache.shared.labels(for: row.id, stamp: stamp, ticket: cache) {
                    labels = cached
                    reused += 1
                } else {
                    labels = (try? archiveTopics(asset))?.map(\.id)
                    if let labels, let cache {
                        guard await authorized(), witness.unchanged else { throw AtlasError.core(code: "source_denied") }
                        if let stamp, await PhotoArchiveTopicCache.shared.store(labels, for: row.id, stamp: stamp, ticket: cache) { indexed += 1 }
                        else { cacheSkipped += 1 }
                    }
                }
                if let labels {
                    checked += 1
                    if let label = labels.first(where: wanted.matches) {
                        guard matchedIDs.insert(row.id).inserted else { throw AtlasError.core(code: "conflict") }
                        matches.append(ArchiveMatch(row: row, label: label))
                    }
                }
            }
            if index.isMultiple(of: 16) { await progress(index + 1, assets.count) }
            await Task.yield()
        }
        try Task.checkCancellation()
        guard allowed, witness.unchanged, await authorized() else { throw AtlasError.core(code: "source_denied") }
        if let cache, month.isEmpty, !favourites {
            _ = await PhotoArchiveTopicCache.shared.pruneOutside(seenIDs, ticket: cache)
        }
        guard allowed, witness.unchanged, await authorized() else { throw AtlasError.core(code: "source_denied") }
        delivered = true
        return ArchiveReport(total: assets.count, checked: checked, indexAvailable: cache != nil, reused: reused, indexed: indexed, cacheSkipped: cacheSkipped, matches: matches, witness: witness)
    }

    private static func archiveAssets(month: String, favourites: Bool) throws -> PHFetchResult<PHAsset> {
        let options = PHFetchOptions()
        var predicates = [NSPredicate(format: "mediaType == %@", NSNumber(value: PHAssetMediaType.image.rawValue))]
        if favourites { predicates.append(NSPredicate(format: "favorite == YES")) }
        if !month.isEmpty {
            guard month.range(of: #"^[0-9]{4}-(0[1-9]|1[0-2])$"#, options: .regularExpression) != nil,
                  !month.hasPrefix("0000"), month != "9999-12",
                  let utc = TimeZone(secondsFromGMT: 0), let first = ISO8601DateFormatter().date(from: month + "-01T00:00:00Z")
            else { throw AtlasError.core(code: "invalid_request") }
            var calendar = Calendar(identifier: .gregorian)
            calendar.timeZone = utc
            guard let end = calendar.date(byAdding: .month, value: 1, to: first) else { throw AtlasError.core(code: "invalid_request") }
            predicates.append(NSPredicate(format: "creationDate >= %@ AND creationDate < %@", first as NSDate, end as NSDate))
        }
        options.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: predicates)
        options.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]
        return PHAsset.fetchAssets(with: options)
    }

    private static func archiveRow(_ asset: PHAsset) -> PhotoTimeline.Row? {
        guard let taken = asset.creationDate, taken <= Date(), asset.mediaType == .image,
              let id = PhotoTimeline.previewID(localIdentifier: asset.localIdentifier) else { return nil }
        let second = Date(timeIntervalSince1970: taken.timeIntervalSince1970.rounded(.down))
        let stamp = ISO8601DateFormatter().string(from: second)
        guard stamp.count == 20, asset.pixelWidth > 0, asset.pixelHeight > 0 else { return nil }
        return PhotoTimeline.Row(id: id, takenAt: second, month: String(stamp.prefix(7)), day: String(stamp.prefix(10)),
                                 kind: "photo", size: "\(asset.pixelWidth)x\(asset.pixelHeight)", favourite: asset.isFavorite)
    }

    private static func archiveStamp(_ asset: PHAsset) -> String? {
        guard let modified = asset.modificationDate?.timeIntervalSince1970, modified.isFinite,
              let created = asset.creationDate?.timeIntervalSince1970, created.isFinite else { return nil }
        return "\(created.bitPattern)|\(modified.bitPattern)|\(asset.pixelWidth)x\(asset.pixelHeight)|\(asset.mediaType.rawValue)"
    }

    private static func archiveTopics(_ asset: PHAsset) throws -> [IngredientPhoto.VisualTopic]? {
        try autoreleasepool {
            guard let image = image(for: asset, fullSize: false),
                  let bitmap = image.cgImage(forProposedRect: nil, context: nil, hints: nil),
                  bitmap.width <= 720, bitmap.height <= 720, allowed else { return nil }
            let topics = try IngredientPhoto.visualTopics(bitmap)
            return allowed && !Task.isCancelled ? topics : nil
        }
    }

    private static func compatible(_ asset: PHAsset, with row: PhotoTimeline.Row) -> Bool {
        let expected: PHAssetMediaType = row.kind == "video" ? .video : .image
        guard asset.mediaType == expected, asset.isFavorite == row.favourite, let date = asset.creationDate,
              date.timeIntervalSince1970.rounded(.down) == row.takenAt.timeIntervalSince1970 else { return false }
        return row.size == "\(asset.pixelWidth)x\(asset.pixelHeight)"
    }
}
