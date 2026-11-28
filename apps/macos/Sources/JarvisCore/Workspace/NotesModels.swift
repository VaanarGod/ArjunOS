// SPDX-License-Identifier: AGPL-3.0-only
// Notes and checklists, ported from Odysseus (core/notes_markdown.py, routes/note). See NOTICE.
import Foundation

public struct NoteItem: Codable, Sendable, Equatable, Hashable { public var index: Int; public var text: String; public var done: Bool; public var indent: Int }

public struct NoteRecord: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var title: String
    public var content: String
    public var noteType: String
    public var color: String?
    public var label: String?
    public var pinned: Bool
    public var archived: Bool
    public var dueDate: String?
    public var `repeat`: String?
    public var source: String?
    public var createdAt: String
    public var updatedAt: String
    public var reminderId: String?
    public var items: [NoteItem]
    public var versionCount: Int
    /// The note's text without its checklist lines (what the card shows above the checkboxes).
    public var prose: String {
        content.split(separator: "\n", omittingEmptySubsequences: false)
            .filter { $0.range(of: #"^\s*[-*+]\s+\[[ xX]\]"#, options: .regularExpression) == nil }
            .joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

public struct NotesList: Codable, Sendable { public var notes: [NoteRecord]; public var labels: [String] }
public struct NoteVersion: Codable, Sendable, Identifiable, Equatable { public var id: String; public var at: String; public var source: String; public var title: String; public var content: String }
struct NoteVersions: Codable { var versions: [NoteVersion] }
public struct NoteTaskResult: Codable, Sendable { public var item: NoteItem; public var note: NoteRecord }
public struct OpenTask: Codable, Sendable, Identifiable, Equatable {
    public var noteId: String; public var noteTitle: String; public var index: Int; public var text: String; public var dueDate: String?
    public var id: String { "\(noteId)#\(index)" }
}
struct OpenTasks: Codable { var tasks: [OpenTask] }
