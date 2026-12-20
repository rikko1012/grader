import Foundation
import WebKit

extension GraderSession: WKDownloadDelegate {
    private static let exportLimit = 25_000_000
    private static let exportTypes = [
        "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp",
        "application/pdf": "pdf", "text/csv": "csv",
        "application/json": "json", "text/plain": "txt"
    ]

    private static func exportExtension(_ name: String, response: URLResponse) -> String? {
        let ext = (name as NSString).pathExtension.lowercased()
        let mime = response.mimeType?.lowercased() ?? ""
        // A blob URL can reach WebKit with a generated name and no filename suffix.
        if ext.isEmpty || ["bin", "download", "blob"].contains(ext) {
            return exportTypes[mime]
        }
        guard ext == "jpeg" || exportTypes.values.contains(ext) else { return nil }
        if let known = exportTypes[mime] { return known }
        return ["", "application/octet-stream", "binary/octet-stream"].contains(mime) ? ext : nil
    }

    private func exportError(_ message: String) {
        guard !signingOut, dialog == nil else { return }
        dialog = SiteDialog(message: message, accept: {}, decline: nil)
    }

    private static func removeExport(_ url: URL?) {
        guard let url, url.isFileURL,
              url.deletingLastPathComponent().standardizedFileURL.path == FileManager.default.temporaryDirectory.standardizedFileURL.path,
              url.lastPathComponent.hasPrefix("PropGrader-"),
              UUID(uuidString: String(url.deletingPathExtension().lastPathComponent.dropFirst("PropGrader-".count))) != nil
        else { return }
        try? FileManager.default.removeItem(at: url)
    }

    func discardExport() {
        let current = activeDownload
        let path = downloadPath
        current?.delegate = nil
        activeDownload = nil
        downloadPath = nil
        current?.cancel { _ in Self.removeExport(path) }
        Self.removeExport(path)
        Self.removeExport(share)
        share = nil
    }

    private func beginExport(_ download: WKDownload, from webView: WKWebView) {
        guard webView === web, !signingOut else {
            download.cancel { _ in }
            return
        }
        guard activeDownload == nil, share == nil else {
            download.cancel { _ in }
            exportError("Finish sharing the current file, then try again.")
            return
        }
        activeDownload = download
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        beginExport(download, from: webView)
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        beginExport(download, from: webView)
    }

    private func finishExport(_ download: WKDownload, error: String? = nil) {
        guard download === activeDownload else { return }
        download.delegate = nil
        activeDownload = nil
        Self.removeExport(downloadPath)
        downloadPath = nil
        if let error, download.webView === web { exportError(error) }
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename name: String, completionHandler: @escaping (URL?) -> Void) {
        guard download === activeDownload, download.webView === web, !signingOut else {
            finishExport(download)
            completionHandler(nil)
            return
        }
        guard let ext = Self.exportExtension(name, response: response) else {
            finishExport(download, error: "This file type can’t be shared from Prop Grader.")
            completionHandler(nil)
            return
        }
        guard response.expectedContentLength <= Int64(Self.exportLimit) else {
            finishExport(download, error: "Choose a smaller export. The limit is 25 MB.")
            completionHandler(nil)
            return
        }
        // Never use a remote filename as a local path.
        let path = FileManager.default.temporaryDirectory
            .appendingPathComponent("PropGrader-" + UUID().uuidString)
            .appendingPathExtension(ext)
        downloadPath = path
        completionHandler(path)
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard download === activeDownload, download.webView === web, !signingOut else {
            finishExport(download)
            return
        }
        guard let path = downloadPath,
              let size = try? path.resourceValues(forKeys: [.fileSizeKey]).fileSize,
              (1...Self.exportLimit).contains(size) else {
            finishExport(download, error: "The file was empty or too large. Try another export up to 25 MB.")
            return
        }
        guard share == nil else {
            finishExport(download, error: "Finish sharing the current file, then try again.")
            return
        }
        // The share sheet owns this file until dismissal or sign-out.
        downloadPath = nil
        finishExport(download)
        share = path
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        finishExport(download, error: "The export could not be downloaded. Check your connection and try again.")
    }
}
