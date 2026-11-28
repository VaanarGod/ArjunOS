import XCTest
@testable import JarvisCore

final class VoicePlanTests: XCTestCase {
    private func status(setting: String = "auto", active: String, whisperOffer: [String] = [], parakeetOffer: [String] = []) throws -> VoiceStatus {
        let json = """
        {"stt":{"setting":"\(setting)","active":"\(active)","engines":[
          {"id":"whisper","title":"Whisper","ready":\(whisperOffer.isEmpty && active == "whisper"),"via":null,"offer":\(whisperOffer),"whisper_cpp":"/opt/homebrew/bin/whisper-cli"},
          {"id":"parakeet","title":"NVIDIA Parakeet","ready":false,"via":null,"offer":\(parakeetOffer)},
          {"id":"apple","title":"Apple on-device speech","ready":true,"via":"macOS","offer":[]}]},
         "tts":{"setting":"auto","active":"apple","speak_replies":true,"engines":[{"id":"piper","title":"Piper","ready":false,"via":null,"offer":["tool.sherpa-onnx"]},{"id":"apple","title":"Apple voices","ready":true,"via":"macOS","offer":[]}]}}
        """.replacingOccurrences(of: "[\"", with: "[\"")
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(VoiceStatus.self, from: Data(json.utf8))
    }

    func testInstalledEngineIsUsed() throws {
        XCTAssertEqual(VoicePlan.onPress(try status(active: "whisper"), declinedDownload: false), .bridge("whisper"))
        XCTAssertEqual(VoicePlan.onPress(try status(active: "parakeet"), declinedDownload: true), .bridge("parakeet"))
    }
    func testNothingInstalledOffersOnceThenApple() throws {
        let s = try status(active: "apple", whisperOffer: ["tool.sherpa-onnx", "stt.whisper-base.en"], parakeetOffer: ["tool.sherpa-onnx", "stt.parakeet-tdt-0.6b-v2"])
        XCTAssertEqual(VoicePlan.onPress(s, declinedDownload: false), .offer(["tool.sherpa-onnx", "stt.whisper-base.en"]))
        XCTAssertEqual(VoicePlan.onPress(s, declinedDownload: true), .apple, "Apple only after the download was declined")
        let p = try status(setting: "parakeet", active: "apple", whisperOffer: ["a"], parakeetOffer: ["tool.sherpa-onnx", "stt.parakeet-tdt-0.6b-v2"])
        XCTAssertEqual(VoicePlan.onPress(p, declinedDownload: false), .offer(["tool.sherpa-onnx", "stt.parakeet-tdt-0.6b-v2"]))
        XCTAssertEqual(VoicePlan.onPress(try status(setting: "apple", active: "apple", whisperOffer: ["a"]), declinedDownload: false), .apple, "chosen on purpose")
        XCTAssertEqual(VoicePlan.onPress(nil, declinedDownload: false), .apple, "no bridge: Apple still works")
    }
    func testDecodesBridgeShape() throws {
        let s = try status(active: "whisper")
        XCTAssertEqual(s.stt.engine("whisper")?.whisperCpp, "/opt/homebrew/bin/whisper-cli"); XCTAssertEqual(s.tts.speakReplies, true)
    }
    func testSpeakableText() {
        XCTAssertEqual(VoicePlan.speakable("## Plan\n**Call** [Alex](https://x.y) at `9`.\n```sh\nrm -rf /\n```"), "Plan Call Alex at 9 . (code omitted)")
    }
}
