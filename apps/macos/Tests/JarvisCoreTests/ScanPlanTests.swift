import XCTest
@testable import JarvisCore

final class ScanPlanTests: XCTestCase {
    private var decoder: JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }

    func testWhenAPDFCountsAsScanned() {
        XCTAssertTrue(ScanPlan.isScanned(chars: 0, pages: 3))
        XCTAssertTrue(ScanPlan.isScanned(chars: 300, pages: 3), "a page number per page is not text")
        XCTAssertFalse(ScanPlan.isScanned(chars: 3000, pages: 3))
        XCTAssertFalse(ScanPlan.isScanned(chars: 0, pages: 0))
    }
    func testMergeKeepsTheOriginalText() {
        XCTAssertEqual(ScanPlan.merge(original: "--- Page 1 ---\nTyped", ocr: "--- Page 2 (read from the scan) ---\nScanned"), "--- Page 1 ---\nTyped\n\n--- Page 2 (read from the scan) ---\nScanned")
        XCTAssertEqual(ScanPlan.merge(original: "", ocr: " x "), "x")
        XCTAssertEqual(ScanPlan.merge(original: "a", ocr: "  "), "a")
    }
    func testGoodEnoughSkipsTheVisionModel() {
        XCTAssertTrue(ScanPlan.goodEnough(pagesRead: 3, pagesTried: 3, chars: 900))
        XCTAssertFalse(ScanPlan.goodEnough(pagesRead: 1, pagesTried: 3, chars: 900), "most pages unread: try the vision model")
        XCTAssertFalse(ScanPlan.goodEnough(pagesRead: 3, pagesTried: 3, chars: 30), "a few stray letters are not a reading")
        XCTAssertFalse(ScanPlan.goodEnough(pagesRead: 0, pagesTried: 0, chars: 0))
    }
    func testWireTypes() throws {
        let v = try decoder.decode(VisionStatus.self, from: Data(#"{"mode":"auto","model":null,"models":[],"max_pages":20,"offer":"ollama.qwen2.5vl-7b"}"#.utf8))
        XCTAssertNil(v.model); XCTAssertEqual(v.offer, "ollama.qwen2.5vl-7b"); XCTAssertEqual(v.maxPages, 20)
        let r = try decoder.decode(OCRResult.self, from: Data(#"{"name":"scan.pdf","text":"--- Page 1 (read from the scan) ---\nHi","model":"e|llava:7b","pages_total":3,"pages_scanned":2,"pages_read":2,"pages_with_text":1,"skipped":0,"warning":null}"#.utf8))
        XCTAssertEqual(r.pagesRead, 2); XCTAssertEqual(r.pagesWithText, 1); XCTAssertNil(r.warning)
    }
}
