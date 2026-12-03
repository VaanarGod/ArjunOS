import Foundation

/// A known MCP server (or a built-in ArjunOS feature) for an app people use on the Mac.
/// Only servers published by the app's maker or the MCP project, or long-standing community ones, are listed.
/// Servers that need an OAuth sign-in are left out: ArjunOS's MCP client doesn't do OAuth yet.
struct ConnectorSuggestion: Identifiable, Hashable {
    enum Kind: Hashable {
        case mcp(name: String, json: String)          // pre-filled in the Add server editor; still needs approval before it runs
        case builtIn(BuiltIn)                         // ArjunOS already covers this app
    }
    enum BuiltIn: Hashable { case appleApps, mail, knowledge }

    let id: String
    let title: String
    let apps: [String]                                // bundle ids that trigger it
    let summary: String
    var needs: String? = nil                          // what the user must have or fill in
    var source: String? = nil                         // who publishes it
    let kind: Kind
}

enum ConnectorCatalog {
    private static var home: String { NSHomeDirectory() }

    static let all: [ConnectorSuggestion] = [
        .init(id: "xcode", title: "Xcode", apps: ["com.apple.dt.Xcode"],
              summary: "Build, run tests and read build errors and project files in the open Xcode workspace.",
              needs: "Xcode 26.3 or later, with external agents allowed in Xcode → Settings → Intelligence. Xcode must be open.", source: "Apple",
              kind: .mcp(name: "xcode", json: #"{ "command": "xcrun", "args": ["mcpbridge"] }"#)),
        .init(id: "figma", title: "Figma (desktop)", apps: ["com.figma.Desktop"],
              summary: "Read the selected frame, its layers, variables and styles, to turn designs into code.",
              needs: "In Figma, open a design file and run Quick actions → Enable desktop MCP server. Figma must be open.", source: "Figma",
              kind: .mcp(name: "figma", json: #"{ "url": "http://127.0.0.1:3845/mcp" }"#)),
        .init(id: "notion", title: "Notion", apps: ["notion.id"],
              summary: "Search, read and update the Notion pages and databases you share with an integration.",
              needs: "A Notion internal integration token (notion.so/profile/integrations), pasted into NOTION_TOKEN.", source: "Notion",
              kind: .mcp(name: "notion", json: """
              { "command": "npx", "args": ["-y", "@notionhq/notion-mcp-server"], "env": { "NOTION_TOKEN": "" } }
              """)),
        .init(id: "github", title: "GitHub", apps: ["com.github.GitHubClient"],
              summary: "Issues, pull requests, code search and repository files on GitHub.",
              needs: "Docker, and a GitHub personal access token in GITHUB_PERSONAL_ACCESS_TOKEN.", source: "GitHub",
              kind: .mcp(name: "github", json: """
              { "command": "docker", "args": ["run", "-i", "--rm", "-e", "GITHUB_PERSONAL_ACCESS_TOKEN", "ghcr.io/github/github-mcp-server"],
                "env": { "GITHUB_PERSONAL_ACCESS_TOKEN": "" } }
              """)),
        .init(id: "chrome-devtools", title: "Chrome DevTools", apps: ["com.google.Chrome", "com.google.Chrome.canary"],
              summary: "Open pages in its own Chrome, read console and network logs, and check performance.",
              needs: "Node.js (npx).", source: "Google",
              kind: .mcp(name: "chrome-devtools", json: #"{ "command": "npx", "args": ["-y", "chrome-devtools-mcp@latest"] }"#)),
        .init(id: "playwright", title: "Playwright browser", apps: ["com.apple.Safari", "company.thebrowser.Browser", "org.mozilla.firefox", "com.microsoft.edgemac", "com.brave.Browser"],
              summary: "Lets a model open and use web pages in a separate browser it controls (not your own signed-in browser).",
              needs: "Node.js (npx). Downloads a browser the first time.", source: "Microsoft",
              kind: .mcp(name: "playwright", json: #"{ "command": "npx", "args": ["-y", "@playwright/mcp@latest"] }"#)),
        .init(id: "git", title: "Git", apps: ["com.microsoft.VSCode", "com.todesktop.230313mzl4w4u92", "dev.zed.Zed", "com.sublimetext.4", "com.apple.Terminal", "com.googlecode.iterm2", "dev.warp.Warp-Stable", "com.jetbrains.intellij", "com.jetbrains.pycharm"],
              summary: "Read history, diffs and branches of one local repository.",
              needs: "uv (uvx). Change the repository path to the project you work on.", source: "MCP project",
              kind: .mcp(name: "git", json: """
              { "command": "uvx", "args": ["mcp-server-git", "--repository", "\(home)/Developer/your-repo"] }
              """)),
        .init(id: "filesystem", title: "Files in a folder", apps: ["com.apple.finder"],
              summary: "Read and write files inside one folder you choose, and nowhere else.",
              needs: "Node.js (npx). Change the folder path if you like.", source: "MCP project",
              kind: .mcp(name: "filesystem", json: """
              { "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "\(home)/Documents"] }
              """)),
        .init(id: "docker", title: "Docker MCP Toolkit", apps: ["com.docker.docker"],
              summary: "One gateway to the MCP servers you switch on in Docker Desktop's MCP Toolkit, each in its own container.",
              needs: "Docker Desktop with MCP Toolkit turned on.", source: "Docker",
              kind: .mcp(name: "docker", json: #"{ "command": "docker", "args": ["mcp", "gateway", "run"] }"#)),
        .init(id: "slack", title: "Slack", apps: ["com.tinyspeck.slackmacgap"],
              summary: "Read channels and threads and post messages through a Slack app you create.",
              needs: "Node.js, a Slack bot token (xoxb-…) and your team id. This is the MCP project's original server, now archived; Slack's own server needs a sign-in ArjunOS can't do yet.", source: "MCP project (archived)",
              kind: .mcp(name: "slack", json: """
              { "command": "npx", "args": ["-y", "@modelcontextprotocol/server-slack"], "env": { "SLACK_BOT_TOKEN": "", "SLACK_TEAM_ID": "" } }
              """)),
        .init(id: "postman", title: "Postman", apps: ["com.postmanlabs.mac"],
              summary: "Work with your Postman workspaces, collections and environments.",
              needs: "Node.js and a Postman API key in POSTMAN_API_KEY.", source: "Postman",
              kind: .mcp(name: "postman", json: """
              { "command": "npx", "args": ["-y", "@postman/postman-mcp-server"], "env": { "POSTMAN_API_KEY": "" } }
              """)),
        .init(id: "blender", title: "Blender", apps: ["org.blenderfoundation.blender"],
              summary: "Inspect and change the open Blender scene.",
              needs: "uv (uvx) and the BlenderMCP add-on installed and connected inside Blender.", source: "Community (blender-mcp)",
              kind: .mcp(name: "blender", json: #"{ "command": "uvx", "args": ["blender-mcp"] }"#)),
        .init(id: "things", title: "Things 3", apps: ["com.culturedcode.ThingsMac"],
              summary: "Read and add to-dos and projects in Things.",
              needs: "uv (uvx).", source: "Community (things-mcp)",
              kind: .mcp(name: "things", json: #"{ "command": "uvx", "args": ["things-mcp"] }"#)),

        // Already built in: no server needed.
        .init(id: "apple-apps", title: "Calendar, Reminders and Notes", apps: ["com.apple.iCal", "com.apple.reminders", "com.apple.Notes"],
              summary: "Built in: chat can read and add events and notes, and the Calendar page handles Reminders.", kind: .builtIn(.appleApps)),
        .init(id: "mail", title: "Mail", apps: ["com.apple.mail", "com.microsoft.Outlook"],
              summary: "Built in: the Mail page reads, summarizes and drafts replies, and the Morning brief includes unread mail.", kind: .builtIn(.mail)),
        .init(id: "knowledge", title: "Messages, WhatsApp, Photos and Obsidian", apps: ["com.apple.MobileSMS", "net.whatsapp.WhatsApp", "com.apple.Photos", "md.obsidian"],
              summary: "Built in: add them as Knowledge sources so chat can search them.", kind: .builtIn(.knowledge)),
    ]

    static func suggestion(for bundleID: String) -> ConnectorSuggestion? { all.first { $0.apps.contains(bundleID) } }
}
