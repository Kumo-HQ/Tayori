import unittest

from tayori.artifacts.guidance import binding_warnings
from tayori.mcp_api.instructions import INSTRUCTIONS


class ArtifactGuidanceTests(unittest.TestCase):
    def test_bound_collection_and_action(self):
        html = ('<section data-tayori-repeat="projects.items"><template>'
                '<p data-tayori-text="item.title"></p></template></section>'
                '<div data-tayori-action="vote"></div>')
        self.assertEqual(binding_warnings(html, {"projects": "approved"},
                                         {"vote": "approved"}), [])

    def test_missing_and_unused(self):
        warnings = binding_warnings(
            '<p data-tayori-text="missing.title"></p>'
            '<div data-tayori-action="vote"></div>',
            {"old": "approved"}, {})
        self.assertEqual({(w["code"], w["alias"]) for w in warnings},
                         {("INVALID_BINDING_REFERENCE", "missing"),
                          ("ACTION_NOT_CONNECTED", "vote"),
                          ("UNUSED_BINDING", "old")})

    def test_unavailable_and_static(self):
        self.assertEqual(binding_warnings("<h1>Static report</h1>", {}, {}), [])
        self.assertEqual(binding_warnings('<meter data-tayori-value="stats.cpu"></meter>',
                                          {"stats": "unavailable"}, {}),
                         [{"code": "BINDING_NOT_APPROVED", "alias": "stats",
                           "kind": "binding"}])

    def test_guidance_preserves_consent(self):
        self.assertIn("establish the necessary live bindings automatically", INSTRUCTIONS)
        self.assertIn("ask a concise clarification before binding", INSTRUCTIONS)
        self.assertIn("never grant access or broaden projections", INSTRUCTIONS)
        self.assertIn("never fabricate records or user responses", INSTRUCTIONS)


    def test_item_scoped_action_guidance(self):
        html = ('<div data-tayori-action="approval" data-tayori-question-id="item-1"></div>'
                '<div data-tayori-action="approval" data-tayori-question-id="item-2"></div>')
        self.assertEqual(binding_warnings(html, {}, {"approval": "approved"}), [])
        self.assertIn('data-tayori-question-id="QUESTION_ID"', INSTRUCTIONS)
        self.assertIn("Do not recycle or overwrite an earlier question ID", INSTRUCTIONS)
        self.assertIn("Do not override user-managed locks", INSTRUCTIONS)
