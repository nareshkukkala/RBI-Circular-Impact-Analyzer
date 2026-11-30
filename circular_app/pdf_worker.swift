import AppKit
import Foundation
import PDFKit
import Vision

struct Result: Encodable {
    let pages: [String]
    let totalPages: Int
    let ocrPages: [Int]
    let truncatedPages: [Int]
}

func recognize(_ bitmap: CGImage) -> String {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US"]
    request.usesLanguageCorrection = false
    do {
        try VNImageRequestHandler(cgImage: bitmap).perform([request])
        let lines = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return lines.joined(separator: "\n")
    } catch {
        return ""
    }
}

if CommandLine.arguments.count > 1 {
    let paths = CommandLine.arguments.dropFirst()
    let pages = paths.map { path -> String in
        guard let image = NSImage(contentsOfFile: path) else { return "" }
        var bounds = CGRect(origin: .zero, size: image.size)
        guard let bitmap = image.cgImage(forProposedRect: &bounds, context: nil, hints: nil) else { return "" }
        return recognize(bitmap)
    }
    let ocrPages = pages.enumerated().compactMap { $0.element.isEmpty ? nil : $0.offset + 1 }
    let truncated = pages.enumerated().compactMap { $0.element.count > 20000 ? $0.offset + 1 : nil }
    let result = Result(
        pages: pages.map { String($0.prefix(20000)) }, totalPages: pages.count,
        ocrPages: ocrPages, truncatedPages: truncated
    )
    try FileHandle.standardOutput.write(contentsOf: JSONEncoder().encode(result))
    exit(0)
}

let input = FileHandle.standardInput.readDataToEndOfFile()
guard let document = PDFDocument(data: input), !document.isLocked, document.pageCount > 0 else {
    exit(2)
}

let pageLimit = 30
var pages: [String] = []
var ocrPages: [Int] = []
var truncatedPages: [Int] = []
for index in 0..<min(document.pageCount, pageLimit) {
    guard let page = document.page(at: index) else {
        pages.append("")
        continue
    }
    let existing = (page.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if !existing.isEmpty {
        pages.append(String(existing.prefix(20000)))
        if existing.count > 20000 { truncatedPages.append(index + 1) }
        continue
    }
    let box = page.bounds(for: .cropBox)
    guard box.width > 0, box.height > 0 else {
        pages.append("")
        continue
    }
    let image = page.thumbnail(of: CGSize(width: 1500, height: 1750), for: .cropBox)
    var imageBounds = CGRect(origin: .zero, size: image.size)
    guard let bitmap = image.cgImage(forProposedRect: &imageBounds, context: nil, hints: nil) else {
        pages.append("")
        continue
    }
    let text = recognize(bitmap)
    pages.append(String(text.prefix(20000)))
    if text.count > 20000 { truncatedPages.append(index + 1) }
    if !text.isEmpty {
        ocrPages.append(index + 1)
    }
}
let result = Result(pages: pages, totalPages: document.pageCount, ocrPages: ocrPages, truncatedPages: truncatedPages)
try FileHandle.standardOutput.write(contentsOf: JSONEncoder().encode(result))
