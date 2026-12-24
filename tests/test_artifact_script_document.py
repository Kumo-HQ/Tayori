import hashlib
import base64
import unittest
from tayori.artifacts import renderer, script_document, scripts

class ScriptDocument(unittest.TestCase):
    def test_source_is_inert_and_policy_explicit(self):
        digest="sha256-"+base64.b64encode(hashlib.sha256(b"test").digest()).decode()
        manifest=scripts.normalize("demo",[{"url":"https://cdn.example.com/chart.js","integrity":digest,"type":"module"}],"document.getElementById('app').textContent='hi';",{},["https://assets.example.com"])
        doc=script_document.document(manifest).decode()
        self.assertIn("script-src data: https://cdn.example.com/chart.js",doc)
        self.assertIn('integrity="'+digest+'"',doc)
        self.assertIn('crossorigin="anonymous"',doc)
        self.assertIn("connect-src https://assets.example.com",doc)
        self.assertIn("frame-src",doc)
        self.assertNotIn("script-src nonce",doc)
        self.assertNotIn("document.getElementById('app')",doc)
        with self.assertRaises(ValueError):
            script_document.document(manifest,["https://assets.example.com/"])
        with self.assertRaises(ValueError):
            script_document.document(manifest,["https://cdn.example.com/"])
        source='<div data-tayori-script-widget="demo" onclick="alert(1)"></div><iframe src="https://evil.example.net/"></iframe><script>alert(2)</script>'
        outer=renderer.document(source,["https://cdn.example.com/chart.js"],["https://assets.example.com"])
        self.assertIn('data-tayori-script-widget="demo"',outer)
        self.assertIn('frame-src blob:',outer)
        self.assertNotIn('<iframe src=',outer)
        self.assertNotIn('onclick=',outer)
        self.assertNotIn('alert(2)',outer)
        ordinary=renderer.document('<p>Ordinary declarative dashboard</p>')
        self.assertNotIn("https://cdn.example.com",ordinary)
        self.assertIn("connect-src &#x27;none&#x27;",ordinary)

if __name__=="__main__":unittest.main()
