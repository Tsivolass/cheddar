import AVFoundation

/// The microphone and the speaker during a call: 16-bit mono at 16 kHz, both ways. The phone takes the echo out by itself.
final class Sound {
    var muted = false
    private let engine = AVAudioEngine(), player = AVAudioPlayerNode()
    private let speech = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16_000, channels: 1, interleaved: false)!
    private let send: (Data) -> Void
    private var converter: AVAudioConverter?
    private var block = Data()          // only touched by the thread of the microphone
    private var waiting = 0             // samples that are still to be played, on the main thread
    private var flowing = false
    private var watching: NSObjectProtocol?

    init(_ send: @escaping (Data) -> Void) throws {
        self.send = send
        try engine.inputNode.setVoiceProcessingEnabled(true)
        engine.attach(player)
        engine.connect(player, to: engine.mainMixerNode, format: speech)
        try begin()
        // A headset was plugged in, for example: the engine stops, and has to be set up anew.
        watching = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { [weak self] _ in try? self?.begin() }
    }

    private func begin() throws {
        let input = engine.inputNode
        input.removeTap(onBus: 0)
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: format.sampleRate, channels: 1, interleaved: false) else {
            throw NSError(domain: "Cheddar", code: 1)
        }
        converter = AVAudioConverter(from: mono, to: speech)
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in self?.heard(buffer, mono) }
        engine.prepare()
        try engine.start()
        player.play()
        waiting = 0
        flowing = false
    }

    private func heard(_ buffer: AVAudioPCMBuffer, _ mono: AVAudioFormat) {
        // With voice processing there can be several channels, and the first one is the clean voice.
        guard let converter, buffer.frameLength > 0, let from = buffer.floatChannelData, let one = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: buffer.frameLength), let into = one.floatChannelData,
              let out = AVAudioPCMBuffer(pcmFormat: speech, frameCapacity: AVAudioFrameCount(Double(buffer.frameLength) * 16_000 / mono.sampleRate) + 32) else { return }
        one.frameLength = buffer.frameLength
        into[0].update(from: from[0], count: Int(buffer.frameLength))
        var given = false
        converter.convert(to: out, error: nil) { _, status in
            status.pointee = given ? .noDataNow : .haveData
            defer { given = true }
            return given ? nil : one
        }
        guard let clean = out.floatChannelData?[0] else { return }
        for i in 0..<Int(out.frameLength) {
            let value = Int16(max(-1, min(1, clean[i])) * 32767)
            block.append(UInt8(truncatingIfNeeded: value))
            block.append(UInt8(truncatingIfNeeded: value >> 8))
        }
        while block.count >= 1280 {     // 40 ms
            let part = Data(block.prefix(1280))
            block = Data(block.dropFirst(1280))
            DispatchQueue.main.async { [weak self] in
                guard let self, !self.muted else { return }
                self.send(part)
            }
        }
    }

    /// What arrives comes in fits and starts, so a little of it is kept in store: a tenth of a second at first, and at most half a second.
    func add(_ data: Data) {
        let count = data.count / 2
        guard count > 0, waiting < 8_000, let buffer = AVAudioPCMBuffer(pcmFormat: speech, frameCapacity: AVAudioFrameCount(count + 1_600)), let out = buffer.floatChannelData?[0] else { return }
        let quiet = waiting == 0 ? 1_600 : 0
        for i in 0..<quiet { out[i] = 0 }
        let bytes = [UInt8](data)
        for i in 0..<count { out[quiet + i] = Float(Int16(bitPattern: UInt16(bytes[2 * i]) | UInt16(bytes[2 * i + 1]) << 8)) / 32768 }
        buffer.frameLength = AVAudioFrameCount(quiet + count)
        waiting += quiet + count
        player.scheduleBuffer(buffer) { [weak self] in
            DispatchQueue.main.async { if let self { self.waiting = max(0, self.waiting - quiet - count) } }
        }
    }

    func close() {
        if let watching { NotificationCenter.default.removeObserver(watching) }
        engine.inputNode.removeTap(onBus: 0)
        player.stop()
        engine.stop()
    }
}
