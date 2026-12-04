from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from intelligence.types import RoutingError
from jarvis.ui.nexus.service import NexusAPI
from jarvis_core.education.scene_spec import (
    answer_component,
    demo_scene,
    generate_scene,
    validate_scene,
)


class RouterStub:
    def __init__(self, text: str) -> None:
        self.text = text
        self.request = None

    def complete(self, request):
        self.request = request
        return SimpleNamespace(
            text=self.text, provider="ollama", model="installed-model",
            latency_s=0.1,
        )


class RouterSequence:
    def __init__(self, texts):
        self.texts = list(texts)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        text = self.texts.pop(0)
        return SimpleNamespace(text=text, provider="ollama", model="installed-model",
                               latency_s=0.1)


class SceneSpecTests(unittest.TestCase):
    def test_all_three_demonstrations_are_valid_and_teach_steps(self) -> None:
        for name in ("plant-cell", "cpu-architecture", "gear-train"):
            with self.subTest(name=name):
                scene = demo_scene(name)
                self.assertGreaterEqual(len(scene["objects"]), 3)
                self.assertGreaterEqual(len(scene["steps"]), 3)
                self.assertEqual(validate_scene(scene), scene)
        gears = demo_scene("gear-train")["objects"]
        self.assertEqual([part["teeth"] for part in gears if part["geometry"] == "gear"], [16, 8, 16])

    def test_scene_validation_rejects_executable_or_unsupported_data(self) -> None:
        scene = demo_scene("plant-cell")
        scene["script"] = "run this"
        with self.assertRaises(ValueError):
            validate_scene(scene)
        scene = demo_scene("plant-cell")
        scene["objects"][0]["geometry"] = "javascript"
        with self.assertRaises(ValueError):
            validate_scene(scene)

    def test_generated_json_is_validated_and_router_allows_cloud(self) -> None:
        scene = demo_scene("plant-cell")
        router = RouterStub("```json\n" + json.dumps(scene) + "\n```")

        result = generate_scene("explain a plant cell", router=router)

        self.assertTrue(result["ok"])
        self.assertEqual(result["scene"], scene)
        self.assertEqual(result["provider"], "ollama")
        self.assertEqual(router.request.privacy, "any")

    def test_model_output_with_unbounded_geometry_is_rejected(self) -> None:
        scene = demo_scene("cpu-architecture")
        scene["objects"][0]["scale"] = [1000, 1, 1]
        with self.assertRaises(ValueError):
            generate_scene("CPU", router=RouterStub(json.dumps(scene)))

    def test_incomplete_model_json_gets_one_bounded_repair_attempt(self):
        scene = demo_scene("plant-cell")
        router = RouterSequence(['{"topic":"broken", "objects":[', json.dumps(scene)])
        result = generate_scene("plant cell", router=router)
        self.assertTrue(result["ok"])
        self.assertEqual(len(router.requests), 2)
        self.assertEqual(router.requests[1].max_tokens, 1800)

    def test_small_model_scene_json_is_canonicalized_without_executing_code(self) -> None:
        model_scene = {
            "topic": "Water molecule",
            "object": [
                {"id": "O1", "name": "Oxygen Atom", "geometry": "sphere",
                 "position": [0, 0, 0], "scale": 1, "color": "blue",
                 "description": "Central oxygen atom"},
                {"id": "H2", "name": "Hydrogen Atom", "geometry": "sphere",
                 "position": [1, 0, 0], "scale": 0.6, "color": "red",
                 "description": "Hydrogen atom bonded to oxygen"},
            ],
            "steps": [
                {"title": "Atoms", "text": "Oxygen is central.", "focus": "oxygen",
                 "camera": "wide"},
            ],
            "script": "must be ignored",
        }
        result = generate_scene("water molecule", router=RouterStub(json.dumps(model_scene)))

        scene = result["scene"]
        self.assertEqual(len(scene["objects"]), 2)
        self.assertEqual(scene["objects"][0]["id"], "o1")
        self.assertEqual(scene["objects"][0]["scale"], [1, 1, 1])
        self.assertEqual(scene["steps"][0]["focus"], "o1")
        self.assertEqual(scene["steps"][0]["camera"], [0, 0, 10])
        self.assertIn("Simplified educational model", scene["notes"])
        self.assertNotIn("script", scene)

    def test_follow_up_is_contextual_and_allows_cloud_routing(self) -> None:
        router = RouterStub("It moves instructions between the CPU and memory.")
        result = answer_component("CPU", "Memory interface", "Moves data.", "What does it do?", router)

        self.assertEqual(result["answer"], router.text)
        self.assertEqual(router.request.privacy, "any")
        self.assertIn("Memory interface", router.request.messages[0].content)

    def test_nexus_route_serves_reviewed_demo(self) -> None:
        result = NexusAPI(push=None).route("3d.demo", {"name": "gear-train"})

        self.assertTrue(result["ok"])
        self.assertEqual(result["scene"]["topic"], "Gear train")

    def test_nexus_route_returns_model_failures_as_normal_ui_errors(self):
        api = NexusAPI(push=None)
        with patch("jarvis_core.education.scene_spec.generate_scene",
                   side_effect=RoutingError("all models unavailable")):
            result = api.route("3d.generate", {"topic": "CPU"})
        self.assertFalse(result["ok"])
        self.assertIn("all models unavailable", result["error"])

    def test_nexus_scene_generation_uses_the_configured_shared_router(self):
        api = NexusAPI(push=None)
        router = object()
        with patch.object(api.chat, "_settings_and_preferences",
                          return_value=(None, {"mode": "automatic"})), \
                patch.object(api.chat._monitor, "online", return_value=True), \
                patch.object(api.chat, "_router", return_value=router) as make_router, \
                patch("jarvis_core.education.scene_spec.generate_scene",
                      return_value={"ok": True, "provider": "gemini"}) as generate:
            result = api.route("3d.generate", {"topic": "CPU"})

        self.assertEqual(result["provider"], "gemini")
        make_router.assert_called_once_with(True, "automatic", {"mode": "automatic"})
        generate.assert_called_once_with("CPU", router=router)


if __name__ == "__main__":
    unittest.main()
