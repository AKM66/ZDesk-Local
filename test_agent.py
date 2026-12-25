import json
import unittest
from unittest.mock import patch, MagicMock
import agent

class ActionTests(unittest.TestCase):
	def test_click(self):
		with patch.object(agent, "USER") as user:
			user.SetCursorPos.return_value = 1
			agent.perform({"action": "click", "x": 10, "y": 20}, (100, 100))
			user.SetCursorPos.assert_called_once_with(10, 20)
			self.assertEqual([c.args[0] for c in user.mouse_event.call_args_list], [2, 4])
			with self.assertRaises(ValueError):
				agent.perform({"action": "click", "x": 100, "y": 0}, (100, 100))
			self.assertEqual(user.SetCursorPos.call_count, 1)
	def test_model_request(self):
		import io
		content = json.dumps({"action": "done", "reason": "ok"})
		body = json.dumps({"message": {"content": content}}).encode()
		with patch("agent.urllib.request.urlopen") as urlopen:
			urlopen.return_value.__enter__.return_value = io.BytesIO(body)
			result = agent.ask_model("test", (100, 100), "YWJj")
			self.assertEqual(result, {"action": "done", "reason": "ok"})
			req = urlopen.call_args.args[0]
			payload = json.loads(req.data)
			self.assertEqual(payload["messages"][0]["images"], ["YWJj"])
			self.assertFalse(payload["stream"])
