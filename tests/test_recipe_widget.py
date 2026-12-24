"""Recipe widgets are scoped to an explicit typed field and the trusted bundle."""
import html
import json
import unittest
from unittest.mock import patch
from tayori.artifacts import bindings, renderer
from tayori.artifacts.recipe_input import recipe_value, RECIPE_TYPE
from tayori.resources import contracts


def demo():
    return {
        "schemaVersion":"1.0","title":"Rice teaching example","locale":"en",
        "servings":{"mode":"adjustable","base":2},"iconMode":"all",
        "ingredientDetails":{"enabled":True,"showNutrition":True},
        "ingredients":[{"id":"rice","label":"Rice","catalogId":"rice","quantity":{"amount":1,"unit":"cup"},"image":{"source":"catalog","style":"cute-cel","fallback":"none"}},
                       {"id":"water","label":"Water","catalogId":"water","quantity":{"amount":1.5,"unit":"cup"},"image":{"source":"catalog","style":"cute-cel","fallback":"none"}}],
        "actions":[{"id":"measure","label":"Measure rice","duration":0,"after":[],"uses":["rice","water"],"techniques":["measure"],"image":{"source":"catalog","style":"cute-cel","fallback":"none"}},
                   {"id":"cook","label":"Cook rice","duration":20,"after":["measure"],"uses":[],"techniques":["boil"],"image":{"source":"catalog","style":"cute-cel","fallback":"none"}}],"final":"cook",
    }


class RecipeWidget(unittest.TestCase):
    def test_only_explicit_recipe_field_is_structured(self):
        schema={"type":"object","properties":{"recipe":{"type":"object","x-tayori-widget":"recipe-visualizer"},"other":{"type":"object","properties":{"visible":{"type":"string"}}},"text":{"type":"string"}}}
        self.assertIsNotNone(contracts.serialize(schema))
        fields=contracts.fields(schema)
        self.assertEqual(fields,{"other.visible":["string"],"recipe":[RECIPE_TYPE],"text":["string"]})
        value={"recipe":demo(),"other":{"private":"secret"},"text":"ok"}
        self.assertEqual(bindings.project(value,{"r":"recipe","o":"other"},fields),{"r":demo(),"o":None})
        self.assertEqual(bindings.project(value,{"r":"recipe"}),{"r":None})
        for wrong in ({"type":"string","x-tayori-widget":"recipe-visualizer"},{"type":"object","x-tayori-widget":"anything"}):
            with self.assertRaises(ValueError):contracts.serialize({"type":"object","properties":{"bad":wrong}})
        with self.assertRaises(ValueError):contracts.serialize({"type":"object","x-tayori-widget":"recipe-visualizer"})
        bad=demo();bad["ingredients"][0]["label"]="x"*70000
        self.assertIsNone(recipe_value(bad))
        self.assertIsNone(bindings.project({"recipe":bad},{"r":"recipe"},fields)["r"])
        self.assertIsNone(recipe_value({"title":"not a recipe","final":"x"}))
        private=demo();private["unrelated_private_field"]="must not project"
        self.assertIsNone(recipe_value(private))
        self.assertIsNone(bindings.project({"recipe":private},{"r":"recipe"},fields)["r"])

    def test_inert_recipe_data_and_fixed_csp(self):
        raw=demo();raw["title"]='</script><img src=x onerror=alert(1)>'
        source=f'<div id="rv" data-tayori-recipe="{html.escape(json.dumps(raw),quote=True)}" onclick="alert(2)"></div><script>alert(3)</script><iframe src="https://evil.invalid"></iframe>'
        with patch.object(renderer,"recipe_bundle",return_value='window.tayoriRecipeSync=()=>{};const literal="</script>";'):
            doc=renderer.document(source)
            self.assertIn('data-tayori-recipe=',doc)
            self.assertIn('&lt;/script&gt;',doc)
            self.assertNotIn('onclick=',doc)
            self.assertNotIn('alert(3)',doc)
            self.assertNotIn('<iframe',doc)
            self.assertIn('https://raw.githubusercontent.com/Kumo-HQ/cooking-catalog/',doc)
            self.assertIn('<\\/script>',doc)
            self.assertEqual(doc.count('<script nonce='),2)
            other=renderer.document('<h2>Normal artifact</h2>')
            self.assertNotIn('https://raw.githubusercontent.com',other)
            self.assertEqual(other.count('<script nonce='),1)
        parser=renderer.Template()
        parser.feed('<p data-tayori-recipe-field="a.recipe">not a widget</p><div data-tayori-recipe-field="a.recipe" data-tayori-recipe-pr="10" data-tayori-action="x"></div>')
        out,_=parser.result()
        self.assertEqual(out.count("data-tayori-recipe-field"),1)
        self.assertIn('data-tayori-recipe-pr="10"',out)
        self.assertNotIn('data-tayori-action="x"',out)


if __name__=="__main__": unittest.main()
