// SPDX-License-Identifier: AGPL-3.0-only
// The system-audio half follows Atticus's MeetingAudio (SaarthurR/atticus-mac, MIT): a ScreenCaptureKit stream with
// capturesAudio on and this app's own sound excluded. Here it writes WAV files instead of feeding a live recognizer.
import AVFoundation
import ScreenCaptureKit

/// Records a call as two 16 kHz mono WAV files: you.wav (the microphone) and others.wav (what the Mac plays: the other people).
/// Both files start at the same moment; gaps (no sound delivered) are filled with silence so the two timelines stay aligned.
final class MeetingRecorder: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private let queue = DispatchQueue(label: "arjun.meeting.audio")
    private var stream: SCStream?
    private let engine = AVAudioEngine()
    private var you: WavWriter?
    private var others: WavWriter?
    private(set) var othersAvailable = false
    var onStreamError: (@Sendable (String) -> Void)?
    // A meeting can last hours: keep the Mac from idle-sleeping or napping the app, follow mic changes (AirPods in or out)
    // and restart the system-sound capture if macOS stops it, so the recording runs until the call really ends.
    private var activity: NSObjectProtocol?
    private var configObserver: NSObjectProtocol?
    private var stopping = false
    private var streamRestarts = 0

    /// Starts both tracks. Throws only if the microphone can't be used; without Screen Recording permission it records you alone.
    func start(youURL: URL, othersURL: URL) async throws {
        guard await AVCaptureDevice.requestAccess(for: .audio) else {
            throw RecorderError("ArjunOS may not use the microphone. Allow it in System Settings → Privacy & Security → Microphone.")
        }
        let started = Date()
        let y = try WavWriter(url: youURL, started: started), o = try WavWriter(url: othersURL, started: started)
        queue.sync { you = y; others = o }

        try startMic()
        activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .idleSystemSleepDisabled], reason: "Recording a meeting")
        configObserver = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil) { [weak self] _ in
            guard let self, !self.stopping else { return }
            self.engine.inputNode.removeTap(onBus: 0)              // the mic changed: carry on with the new one (gaps become silence)
            try? self.startMic()
        }
        try await startSystemAudio()
    }

    private func startMic() throws {
        let input = engine.inputNode, fmt = input.outputFormat(forBus: 0)
        guard fmt.sampleRate > 0, fmt.channelCount > 0 else { throw RecorderError("No microphone is connected.") }
        input.installTap(onBus: 0, bufferSize: 4096, format: fmt) { [weak self] buffer, _ in
            guard let self else { return }
            self.queue.async { self.you?.append(buffer) }
        }
        engine.prepare()
        do { try engine.start() } catch { input.removeTap(onBus: 0); throw RecorderError("The microphone couldn't start (\(error.localizedDescription)).") }
    }

    private func startSystemAudio() async throws {
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            guard let display = content.displays.first else { return }
            let cfg = SCStreamConfiguration()
            cfg.capturesAudio = true; cfg.excludesCurrentProcessAudio = true
            cfg.sampleRate = 48000; cfg.channelCount = 2
            cfg.width = 2; cfg.height = 2; cfg.minimumFrameInterval = CMTime(value: 1, timescale: 1); cfg.showsCursor = false
            let s = SCStream(filter: SCContentFilter(display: display, excludingWindows: []), configuration: cfg, delegate: self)
            try s.addStreamOutput(self, type: .audio, sampleHandlerQueue: queue)
            try await s.startCapture()
            stream = s; othersAvailable = true
        } catch {
            othersAvailable = false                         // no Screen & System Audio Recording permission: your side only
        }
    }

    func stop() async {
        stopping = true
        if let o = configObserver { NotificationCenter.default.removeObserver(o); configObserver = nil }
        if let a = activity { ProcessInfo.processInfo.endActivity(a); activity = nil }
        if let s = stream { try? await s.stopCapture() }
        stream = nil
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        queue.sync {
            let end = Date()
            you?.finish(at: end); others?.finish(at: end)
            you = nil; others = nil
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        guard !stopping else { return }
        self.stream = nil
        guard streamRestarts < 5 else { onStreamError?(error.localizedDescription); return }
        streamRestarts += 1
        Task { [weak self] in                                       // e.g. the screen locked or the display changed: try again
            try? await Task.sleep(nanoseconds: 3_000_000_000)
            guard let self, !self.stopping else { return }
            try? await self.startSystemAudio()
            if self.stream == nil { self.onStreamError?(error.localizedDescription) }
        }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, sample.isValid, let desc = sample.formatDescription,
              let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(desc), let source = AVAudioFormat(streamDescription: asbd),
              let buffer = AVAudioPCMBuffer(pcmFormat: source, frameCapacity: AVAudioFrameCount(sample.numSamples)) else { return }
        buffer.frameLength = buffer.frameCapacity
        guard CMSampleBufferCopyPCMDataIntoAudioBufferList(sample, at: 0, frameCount: Int32(sample.numSamples), into: buffer.mutableAudioBufferList) == noErr else { return }
        others?.append(buffer)                              // already on `queue`
    }
}

struct RecorderError: LocalizedError {
    let message: String
    init(_ m: String) { message = m }
    var errorDescription: String? { message }
}

/// A 16 kHz mono 16-bit WAV written as it goes; the header sizes are fixed when it finishes. Not thread-safe: use one queue.
final class WavWriter {
    static let rate = 16_000.0
    private let handle: FileHandle
    private let started: Date
    private var written = 0                                  // samples
    private var converter: AVAudioConverter?
    private var sourceFormat: AVAudioFormat?
    private let target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: WavWriter.rate, channels: 1, interleaved: true)!

    init(url: URL, started: Date) throws {
        guard FileManager.default.createFile(atPath: url.path, contents: Self.header(samples: 0), attributes: [.posixPermissions: 0o600]) else {
            throw RecorderError("Couldn't create the recording file.")
        }
        handle = try FileHandle(forWritingTo: url); handle.seekToEndOfFile()
        self.started = started
    }

    func append(_ buffer: AVAudioPCMBuffer) {
        if buffer.format != sourceFormat { sourceFormat = buffer.format; converter = AVAudioConverter(from: buffer.format, to: target) }
        guard let converter, let out = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: AVAudioFrameCount(Double(buffer.frameLength) * Self.rate / buffer.format.sampleRate) + 32) else { return }
        var given = false, error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            if given { status.pointee = .noDataNow; return nil }
            given = true; status.pointee = .haveData; return buffer
        }
        guard error == nil, out.frameLength > 0, let data = out.int16ChannelData?[0] else { return }
        // Keep both tracks on the wall clock: anything missing before this buffer becomes silence.
        let due = Int(Date().timeIntervalSince(started) * Self.rate) - Int(out.frameLength)
        if due - written > Int(Self.rate / 2) { pad(due - written) }
        handle.write(Data(bytes: data, count: Int(out.frameLength) * 2)); written += Int(out.frameLength)
    }

    func finish(at end: Date) {
        let due = Int(end.timeIntervalSince(started) * Self.rate)
        if due > written { pad(min(due - written, Int(Self.rate) * 3600)) }
        handle.seek(toFileOffset: 0); handle.write(Self.header(samples: written))
        try? handle.close()
    }

    private func pad(_ n: Int) {
        var left = n
        while left > 0 { let c = min(left, 160_000); handle.write(Data(count: c * 2)); left -= c }
        written += n
    }

    static func header(samples: Int) -> Data {
        let bytes = UInt32(samples * 2)
        var d = Data()
        func u32(_ v: UInt32) { withUnsafeBytes(of: v.littleEndian) { d.append(contentsOf: $0) } }
        func u16(_ v: UInt16) { withUnsafeBytes(of: v.littleEndian) { d.append(contentsOf: $0) } }
        d.append(contentsOf: Array("RIFF".utf8)); u32(36 + bytes); d.append(contentsOf: Array("WAVE".utf8))
        d.append(contentsOf: Array("fmt ".utf8)); u32(16); u16(1); u16(1); u32(UInt32(rate)); u32(UInt32(rate) * 2); u16(2); u16(16)
        d.append(contentsOf: Array("data".utf8)); u32(bytes)
        return d
    }
}
