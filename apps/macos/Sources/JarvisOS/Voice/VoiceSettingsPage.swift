import SwiftUI
import JarvisCore

/// Settings → Voice: the same engines, downloads and voice picker as the Voice screen.
struct VoiceSettingsPage: View {
    var body: some View {
        SettingsPageScaffold(.voice) {
            SettingStatus(text: VoiceEngineGroups.intro, kind: .info)
            VoiceEngineGroups()
        }
    }
}
