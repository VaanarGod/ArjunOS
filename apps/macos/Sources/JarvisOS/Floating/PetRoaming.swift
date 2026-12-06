import AppKit
import JarvisCore

/// Free roam: when nothing is happening the desktop pet wanders along its row of the screen, hops, waves and rests,
/// like a little desk pet. "Lock in Place" (right-click menu) keeps it still. One sleeping task, no timers; it stays
/// still while the chat is open, while you hover or drag it, while the assistant is busy and when Reduce Motion is on.
@MainActor
extension FloatingAssistantController {
    private static let lockKey = "petRoamLocked"
    var roamLocked: Bool { UserDefaults.standard.bool(forKey: Self.lockKey) }

    func setRoamLocked(_ locked: Bool) {
        UserDefaults.standard.set(locked, forKey: Self.lockKey)
        if locked { stopRoamStep() }
    }

    func startRoaming() {
        guard roamTask == nil else { return }
        roamTask = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(Double.random(in: 3...8)))
                guard let self else { return }
                if self.canRoam { await self.roamStep() }
            }
        }
    }

    /// Ends whatever the pet is doing on its own, freezing a walk or hop where it is.
    func stopRoamStep() {
        guard petRoamState != nil else { return }
        petRoamState = nil
        if let p = roamPanel {
            let here = p.frame
            NSAnimationContext.runAnimationGroup { ctx in ctx.duration = 0; p.animator().setFrame(here, display: true) }
        }
    }

    private var canRoam: Bool {
        !roamLocked && desktopPetVisible && !chatOpen && !petHovering && !petDragging && !reduceMotion
            && roamModelIdle && Date() > roamBusyUntil && roamPanel?.isVisible == true
    }

    private func roamStep() async {
        switch Int.random(in: 0..<10) {
        case 0..<5: await walk()
        case 5..<7: await hop()
        case 7: await pose(.waving, seconds: 1.6)
        default: break                       // just sit and idle for a while
        }
    }

    /// Wanders to a random spot anywhere on the screen, in any direction. Mostly sideways it runs left/right; when the trip
    /// is mostly upward it uses the jump row (a climb/float), mostly downward the run row facing its way.
    private func walk() async {
        guard let p = roamPanel, let vis = roamVisibleFrame else { return }
        var f = p.frame
        let angle = Double.random(in: 0..<(2 * .pi))
        let dist = CGFloat.random(in: 100...420)
        var dx = dist * CGFloat(cos(angle)), dy = dist * CGFloat(sin(angle))
        if f.minX + dx < vis.minX || f.maxX + dx > vis.maxX { dx = -dx }      // bounce off the edges
        if f.minY + dy < vis.minY || f.maxY + dy > vis.maxY { dy = -dy }
        dx = min(max(dx, vis.minX - f.minX), vis.maxX - f.maxX)
        dy = min(max(dy, vis.minY - f.minY), vis.maxY - f.maxY)
        let len = hypot(dx, dy)
        guard len > 30 else { return }
        let seconds = Double(len) / 80                        // a gentle pace
        // Same mapping as dragging: moving right shows the sheet's "running-left" row.
        if dy > abs(dx) * 1.5 { petRoamState = .jumping }
        else { petRoamState = dx > 0 ? .runningLeft : .runningRight }
        f.origin.x += dx; f.origin.y += dy
        await animate(p, to: f, seconds: seconds, timing: .easeInEaseOut)
        petRoamState = nil
        if !petDragging { roamSettled() }
    }

    private func hop() async {
        guard let p = roamPanel else { return }
        let base = p.frame
        var up = base; up.origin.y += 36
        petRoamState = .jumping
        await animate(p, to: up, seconds: 0.28, timing: .easeOut)
        if petRoamState == .jumping { await animate(p, to: base, seconds: 0.32, timing: .easeIn) }
        try? await Task.sleep(for: .seconds(0.4))
        if petRoamState == .jumping { petRoamState = nil }
    }

    private func pose(_ state: CodexPetState, seconds: Double) async {
        petRoamState = state
        try? await Task.sleep(for: .seconds(seconds))
        if petRoamState == state { petRoamState = nil }
    }

    /// Moves the window with AppKit's own animation; stops early (where it is) if you grab the pet or open the chat.
    private func animate(_ p: NSWindow, to frame: CGRect, seconds: Double, timing: CAMediaTimingFunctionName) async {
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            NSAnimationContext.runAnimationGroup({ ctx in
                ctx.duration = seconds
                ctx.timingFunction = CAMediaTimingFunction(name: timing)
                p.animator().setFrame(frame, display: true)
            }, completionHandler: { done.resume() })
        }
    }
}
