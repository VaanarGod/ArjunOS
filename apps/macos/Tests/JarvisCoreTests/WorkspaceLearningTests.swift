// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Settings → Learning: JSON copied from the live Python endpoints.
final class WorkspaceLearningTests: XCTestCase {
    private func decoder() -> JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }

    func testSkillListDecodes() throws {
        let json = #"""
        {"skills": [{"id": "plan-a-trip", "name": "plan-a-trip", "description": "Plan a trip", "version": "1.0.0", "category": "general", "tags": ["t"], "platforms": [], "requires_toolsets": [], "fallback_for_toolsets": [], "status": "published", "confidence": 0.8, "source": "user", "teacher_model": null, "owner": null, "created": "2026-11-27T19:08:02Z", "when_to_use": "trips", "procedure": ["a", "b"], "pitfalls": [], "verification": [], "body_extra": "", "uses": 0, "last_used": null, "path": "/x/SKILL.md", "title": "Plan a trip", "problem": "trips", "solution": "a", "steps": ["a", "b"], "audit_verdict": null, "audit_summary": null, "audited_at": null, "improvements": null}]}
        """#
        let l = try decoder().decode(SkillList.self, from: Data(json.utf8))
        let s = try XCTUnwrap(l.skills.first)
        XCTAssertEqual(s.name, "plan-a-trip"); XCTAssertEqual(s.status, "published"); XCTAssertEqual(s.procedure, ["a", "b"])
        XCTAssertEqual(s.whenToUse, "trips"); XCTAssertNil(s.auditVerdict); XCTAssertEqual(s.uses, 0)
    }

    func testStatusAndPatch() throws {
        let s = try decoder().decode(LearningStatus.self, from: Data(#"{"auto_memory": true, "auto_skills": true, "skill_review": false, "use_skills": true, "last": {}, "skills": 3}"#.utf8))
        XCTAssertTrue(s.autoMemory); XCTAssertFalse(s.skillReview); XCTAssertEqual(s.skills, 3)
        let e = JSONEncoder(); e.keyEncodingStrategy = .convertToSnakeCase
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: e.encode(BridgeClient.LearningPatch(autoMemory: false))) as? [String: Any])
        XCTAssertEqual(obj["auto_memory"] as? Bool, false); XCTAssertNil(obj["auto_skills"])
    }
}
