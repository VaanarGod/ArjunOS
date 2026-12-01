# ArjunOS for iPhone

A native SwiftUI companion for ArjunOS on your Mac, in the Mac app's Dark design. **Home** shows whether the Mac is
reachable, the active model and agent, what's connected on the Mac (models, mail, WhatsApp, MCP, reminders, voice), running
crews and agent tasks, Tailscale status and recent chats. **Chats** streams answers from your Mac's models (optionally as one of
your agents). **Voice** is a hands-free conversation with an animated orb: hold to talk, or tap the orb and just speak; tap again
to interrupt. Speech is recognised on the iPhone or by your Mac's Whisper, and replies are read with the Mac's voice (Kokoro "Jarvis" by
default, one sentence at a time so it starts quickly) or an iPhone voice. You can add up to 4 photos (camera or library) and ask
about them; the Mac's model must be able to see (qwen3.5:2b can). The app reconnects by itself when the network changes or the Mac comes back. It talks only to your Mac's **Remote access** server, over your Wi-Fi or
Tailscale. Nothing goes through a cloud service. It reuses `JarvisCore` from `apps/macos` (the chat models, the conversation
store and `CompanionClient`).

| File | What it is |
|---|---|
| `ArjunPhone.xcodeproj` | Xcode project (one iOS app target, local package `../macos` for `JarvisCore`) |
| `Sources/ArjunPhone/PhoneModel.swift` | State: pairing (token in the iPhone Keychain), connection + reconnect, models, agents, Mac status, conversations (JSON on the phone) |
| `Sources/ArjunPhone/Views.swift` | App, tabs, pairing (QR scan or pasted link), chat list, chat, settings, dictation |
| `Sources/ArjunPhone/DashboardView.swift` | Home dashboard and the model / agent picker |
| `Sources/ArjunPhone/VoiceController.swift`, `VoiceViews.swift` | Voice mode: push-to-talk, hands-free, speech to text, spoken replies, orb, voice settings |
| `Sources/ArjunPhone/NetworkWatch.swift`, `TailscaleHelpView.swift` | Network changes, Tailscale detection on the iPhone, connection diagnostics and setup steps |
| `Sources/ArjunPhone/PhoneTheme.swift` | Colours and cards shared with the Mac's Dark design |
| `Info.plist` | Allows plain http to your local network and `*.ts.net` (the Mac) only |
| `../macos/Sources/JarvisCore/CompanionClient.swift`, `CompanionDashboard.swift` | Pairing-code parser and the client for `/api/companion/*` (chat, status, agents, activity, voice) |

## Install on your iPhone (free Apple ID, no paid developer account)

**Quickest:** after steps 1 and 4 below (Apple ID in Xcode, phone connected and trusted with Developer Mode on), run

```bash
scripts/install-iphone.sh --launch
```

It finds your team and your iPhone, builds, signs and installs the app. Options: `--device <name>`, `--team <ID>`,
`--bundle-id local.arjunos.phone.yourname` (if the default is taken), `--dry-run`, `--build-only`. Run it again every 7 days
with a free Apple ID. The steps below do the same by hand in Xcode.

1. **On the Mac:** install Xcode from the App Store and open it once. In Xcode → Settings → Accounts, add your Apple ID.
2. Open `apps/ios/ArjunPhone.xcodeproj` in Xcode.
3. Select the **ArjunOS** target → **Signing & Capabilities** → tick *Automatically manage signing* → *Team*: your name
   (Personal Team). If Xcode says the bundle identifier is taken, change `local.arjunos.phone` to something unique,
   e.g. `local.arjunos.phone.yourname`.
4. Connect the iPhone with a cable (or use the same Wi-Fi after the first time), unlock it and tap *Trust This Computer*.
   On the iPhone turn on **Settings → Privacy & Security → Developer Mode** (it restarts the phone).
5. In Xcode pick your iPhone as the run destination and press **Run** (⌘R).
6. The first time, iOS blocks the app: on the iPhone open **Settings → General → VPN & Device Management**, tap your Apple ID
   under *Developer App* and choose **Trust**. Open ArjunOS again.

With a free Apple ID the app is signed for **7 days**; after that, connect the phone and press Run in Xcode again
(your chats stay on the phone). A paid Apple Developer account signs it for a year.

## Pair it with your Mac

1. On the Mac: ArjunOS → **Settings → Remote access** → switch it on.
2. **Same Wi-Fi:** nothing else to do. **Away from home:** install [Tailscale](https://tailscale.com) on the Mac and the iPhone and
   sign in to the same tailnet; the Mac then also offers its Tailscale address (100.x.y.z), which works from anywhere.
3. Choose the address (Wi-Fi or Tailscale), type a device name and click **Pair a device**. A QR code appears once.
4. On the iPhone: open ArjunOS → **Scan the pairing code** (or paste the link shown under the code) → **Connect**.
   iOS asks to allow *Local Network* access: allow it.
5. Pick a model in the chat's model menu and start chatting. Pull down on the chat list to reconnect.

A paired phone can only chat with your models: it can't control the Mac, read files, mail or notes, or run commands.
If you turn on **Show my agents and activity on paired phones** (Mac: Settings → Remote access), it can also chat with your agents
(their instructions only; their tools never run from the phone) and see the names and states of running crews, agent tasks and
reminders. Tailscale on the Mac is managed from the Mac only (Settings → Tailscale); the phone just checks and explains the connection
(Settings → Connection help and Tailscale).
Remove it any time in Settings → Remote access → Paired devices. The pairing code only works for private-network
addresses (192.168.x, 10.x, 172.16–31.x, 100.64–127.x Tailscale, `*.local`, `*.ts.net`).

## Build check (no phone needed)

```bash
xcodebuild -project apps/ios/ArjunPhone.xcodeproj -scheme ArjunOS -destination 'generic/platform=iOS Simulator' build
```
