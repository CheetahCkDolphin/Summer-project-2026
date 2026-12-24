import unittest
from unittest.mock import patch, MagicMock, mock_open
import json
import io
import os
import base64

# Import the code to test
import mcp_server
import agentic_ai
import server

class TestMCPServer(unittest.TestCase):
    def test_get_nsda_guidelines_valid(self):
        rules = mcp_server.get_nsda_guidelines("oratory")
        self.assertIn("Original Oratory", rules)
        self.assertIn("Time Limit", rules)

    def test_get_nsda_guidelines_informative_visual_aids(self):
        rules = mcp_server.get_nsda_guidelines("informative")
        self.assertIn("Informative Speaking", rules)
        self.assertIn("Visual Aids: PERMITTED", rules)

    def test_get_nsda_guidelines_all_events(self):
        events = ["usx", "ix", "impromptu", "dramatic", "humorous", "duo", "poi", "prose", "poetry", "declamation", "expository"]
        for event in events:
            rules = mcp_server.get_nsda_guidelines(event)
            self.assertNotIn("Unknown event", rules, f"Event {event} should be recognized in NSDA database")

    def test_get_nsda_guidelines_invalid(self):
        rules = mcp_server.get_nsda_guidelines("nonexistent_event")
        self.assertIn("Unknown event", rules)

    def test_get_judges_expectations_valid(self):
        exp = mcp_server.get_judges_expectations("informative")
        self.assertIn("Informative Speaking", exp)
        self.assertIn("Topic & Value", exp)

    def test_get_vocal_coaching_tips_valid(self):
        tips = mcp_server.get_vocal_coaching_tips("sorrow")
        self.assertEqual(tips["emotion"], "Sorrow & Grief")
        self.assertTrue(len(tips["suggestions"]) > 0)

    def test_get_vocal_coaching_tips_synonym(self):
        tips = mcp_server.get_vocal_coaching_tips("grief")
        self.assertEqual(tips["emotion"], "Sorrow & Grief")


class TestAgenticAI(unittest.TestCase):
    @patch('agentic_ai.genai.Client')
    def test_analyze_speech_emotions(self, mock_genai_client_class):
        mock_client = MagicMock()
        mock_genai_client_class.return_value = mock_client
        
        # Mock response from Gemini
        mock_response = MagicMock()
        # Mock structured response text
        mock_response.text = json.dumps({
            "vocal_modulation_cues": [
                {
                    "segment": "Hello world",
                    "primary_emotion": "joy",
                    "coaching_tip": "Speak with a smile"
                }
            ],
            "overall_feedback": "Great delivery!"
        })
        mock_client.models.generate_content.return_value = mock_response

        # Mock MCP queries and environment to avoid active stdio subprocess connection during unit tests
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake_key"}):
            with patch('agentic_ai.get_nsda_info_from_mcp', return_value=("Rules content", "Expectations content")):
                with patch('agentic_ai.get_coaching_tips_from_mcp', return_value={"emotion": "Joy", "suggestions": []}):
                    # Run function
                    result = agentic_ai.analyze_speech_emotions("Hello world", "oratory")
                    self.assertIn("vocal_modulation_cues", result)
                    self.assertEqual(result["overall_feedback"], "Great delivery!")

    @patch('agentic_ai.genai.Client')
    def test_synthesize_speech_audio(self, mock_genai_client_class):
        mock_client = MagicMock()
        mock_genai_client_class.return_value = mock_client
        
        # Mock response audio
        mock_response = MagicMock()
        mock_part = MagicMock()
        mock_part.inline_data.data = b"fake_wav_bytes"
        mock_response.candidates = [MagicMock(content=MagicMock(parts=[mock_part]))]
        mock_client.models.generate_content.return_value = mock_response

        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake_key"}):
            audio = agentic_ai.synthesize_speech_audio("<speak>Test</speak>", "Aoede")
            self.assertEqual(audio, b"fake_wav_bytes")




class TestWebServer(unittest.TestCase):
    def test_server_routes(self):
        # We can construct a mock HTTP request and response flow to verify routing
        # Setup mocks for Agentic AI
        mock_agentic_ai = MagicMock()
        mock_agentic_ai.analyze_speech_emotions.return_value = {"status": "ok"}
        mock_agentic_ai.synthesize_speech_audio.return_value = b"wav_response"
        mock_agentic_ai.synthesize_speech_audio_agentic.return_value = b"wav_response"

        # Mock Request Handler
        class MockSocket:
            def getsockname(self):
                return ('127.0.0.1', 8080)
            def setsockopt(self, *args, **kwargs):
                pass
            def close(self):
                pass

        # We can test the handler directly by instantiating it with StringIO/BytesIO
        # Mock request path and headers
        handler_class = server.NoCacheHTTPRequestHandler
        
        # Helper to run handler on custom path
        def run_handler(method, path, body=b"", headers=None):
            req_stream = io.BytesIO(body)
            res_stream = io.BytesIO()
            
            # Setup mock socket and server
            mock_request = MockSocket()
            mock_server = MagicMock()
            
            # Subclass standard request handler to capture response without printing/writing to stdout
            class TestHandler(handler_class):
                def __init__(self):
                    self.rfile = req_stream
                    self.wfile = res_stream
                    self.request = mock_request
                    self.server = mock_server
                    self.client_address = ('127.0.0.1', 49000)
                    self.headers = headers or {}
                    self.path = path
                    self.command = method
                    self.requestline = f"{method} {path} HTTP/1.1"
                    
                    # Prevent sending header prints
                    self.send_response = MagicMock(side_effect=lambda code, message=None: None)
                    self.send_header = MagicMock(side_effect=lambda keyword, value: None)
                    self.end_headers = MagicMock()
                    
                def setup(self):
                    pass
                def handle(self):
                    pass
                def finish(self):
                    pass
            
            h = TestHandler()
            if method == 'GET':
                h.do_GET()
            elif method == 'POST':
                h.do_POST()
            return h, res_stream.getvalue()

        # Mock sys.modules['agentic_ai'] during the request handler lifecycle
        with patch.dict('sys.modules', {'agentic_ai': mock_agentic_ai}):
            # Test GET / returning 200 or 404 (depending on file exists)
            with patch('http.server.SimpleHTTPRequestHandler.do_GET') as mock_do_get:
                h, res = run_handler('GET', '/')
                mock_do_get.assert_called_once()

            # Test POST /analyze-emotions
            body = json.dumps({"transcript": "Hello", "event": "oratory"}).encode('utf-8')
            headers = {'Content-Length': str(len(body)), 'Content-Type': 'application/json'}
            h, res = run_handler('POST', '/analyze-emotions', body, headers)
            
            h.send_response.assert_called_once_with(200)
            self.assertIn(b"status", res)

            # Test POST /analyze-emotions with invalid JSON
            body = b"{invalid_json"
            headers = {'Content-Length': str(len(body)), 'Content-Type': 'application/json'}
            h, res = run_handler('POST', '/analyze-emotions', body, headers)
            h.send_response.assert_called_once_with(500)
            self.assertIn(b"error", res)

            # Test POST /transcribe with empty body (which fails wave validation)
            body = b""
            headers = {'Content-Length': "0", 'Content-Type': 'audio/wav'}
            h, res = run_handler('POST', '/transcribe', body, headers)
            h.send_response.assert_called_once_with(500)
            self.assertIn(b"error", res)

    def test_agentic_ai_api_key_missing(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                agentic_ai.analyze_speech_emotions("Hello", "oratory")

    def test_agentic_ai_empty_transcript(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake_key"}):
            with self.assertRaises(ValueError):
                agentic_ai.analyze_speech_emotions("", "oratory")

class TestVoiceMcpServer(unittest.TestCase):
    def test_get_nsda_performance_profile(self):
        import voice_mcp_server
        # Test Oratory Sorrow
        profile_json = voice_mcp_server.get_nsda_performance_profile("oratory", "sorrow")
        profile = json.loads(profile_json)
        self.assertEqual(profile["pitch_shift"], "-18%")
        self.assertEqual(profile["rate_shift"], "-22%")
        self.assertIn("sorrow", profile["coaching_instruction"].lower())

        # Test Extemp Anger
        profile_json = voice_mcp_server.get_nsda_performance_profile("extemp", "anger")
        profile = json.loads(profile_json)
        self.assertEqual(profile["pitch_shift"], "-5%")
        self.assertEqual(profile["rate_shift"], "+15%")

    @patch('voice_mcp_server.genai.Client')
    def test_generate_nsda_synthesized_speech_prebuilt(self, mock_genai_client_class):
        import voice_mcp_server
        mock_client = MagicMock()
        mock_genai_client_class.return_value = mock_client

        # Mock response audio
        mock_response = MagicMock()
        mock_part = MagicMock()
        mock_part.inline_data.data = b"mcp_fake_audio_bytes"
        mock_response.candidates = [MagicMock(content=MagicMock(parts=[mock_part]))]
        mock_client.models.generate_content.return_value = mock_response

        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake_key"}):
            res_b64 = voice_mcp_server.generate_nsda_synthesized_speech(
                ssml="<speak>Test</speak>",
                prebuilt_voice="Aoede"
            )
            # Should return base64 encoded bytes
            audio_bytes = base64.b64decode(res_b64.encode('utf-8'))
            self.assertEqual(audio_bytes, b"mcp_fake_audio_bytes")


class TestAgenticVoiceSynthesis(unittest.TestCase):
    @patch('agentic_ai.synthesize_speech_audio')
    @patch('agentic_ai.stdio_client')
    def test_synthesize_speech_audio_agentic_fallback(self, mock_stdio_client, mock_fallback_synth):
        # Setup mock_stdio_client to raise an exception to trigger the fallback path
        mock_stdio_client.side_effect = Exception("Stdio connection failed")
        mock_fallback_synth.return_value = b"fallback_wav_bytes"

        audio = agentic_ai.synthesize_speech_audio_agentic(
            ssml="<speak>Hello</speak>",
            voice_name="Aoede",
            event_type="oratory"
        )
        self.assertEqual(audio, b"fallback_wav_bytes")
        mock_fallback_synth.assert_called_once()


class TestAuthDB(unittest.TestCase):
    def setUp(self):
        import tempfile
        import auth_db
        self.auth_db = auth_db
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_users.db")
        self.env_patcher = patch.dict(os.environ, {"SMART_SPEECH_DB_PATH": self.db_path})
        self.env_patcher.start()
        self.auth_db.init_db()

    def tearDown(self):
        self.env_patcher.stop()
        self.tmp_dir.cleanup()

    def test_no_builtin_default_account(self):
        with self.assertRaises(ValueError):
            self.auth_db.login_user("speaker@nsda.org", "password123")

    def test_register_login_session_logout(self):
        user, token = self.auth_db.register_user("Alex Morgan", "alex@speech.org", "secret123", "Speech Coach")
        self.assertEqual(user["email"], "alex@speech.org")
        self.assertNotIn("password", user)
        self.assertNotIn("password_hash", user)

        # Duplicate email rejected
        with self.assertRaises(ValueError):
            self.auth_db.register_user("Alex Two", "alex@speech.org", "another123")

        # Wrong password rejected
        with self.assertRaises(ValueError):
            self.auth_db.login_user("alex@speech.org", "wrongpass")

        # Valid login by email and by name
        u2, t2 = self.auth_db.login_user("alex@speech.org", "secret123")
        self.assertEqual(u2["id"], user["id"])
        self.assertIsNotNone(self.auth_db.get_user_by_session(t2))

        u3, _ = self.auth_db.login_user("Alex Morgan", "secret123")
        self.assertEqual(u3["id"], user["id"])

        # Logout invalidates session
        self.auth_db.logout_session(t2)
        self.assertIsNone(self.auth_db.get_user_by_session(t2))

    def test_forgot_and_reset_password(self):
        _, old_token = self.auth_db.register_user("Jordan Lee", "jordan@speech.org", "oldpass123")

        # Unknown email does not leak token
        missing = self.auth_db.create_password_reset_token("nobody@speech.org")
        self.assertFalse(missing["found"])
        self.assertIsNone(missing["resetToken"])

        # Known email returns local reset token when SMTP is not configured
        res = self.auth_db.create_password_reset_token("jordan@speech.org")
        self.assertTrue(res["found"])
        self.assertIsNotNone(res["resetToken"])
        reset_code = res["resetToken"]

        # Reset password invalidates old session and allows new login
        user, new_token = self.auth_db.reset_password_with_token(reset_code, "newpass456")
        self.assertEqual(user["email"], "jordan@speech.org")
        self.assertIsNone(self.auth_db.get_user_by_session(old_token))
        self.assertIsNotNone(self.auth_db.get_user_by_session(new_token))

        # Reusing token fails
        with self.assertRaises(ValueError):
            self.auth_db.reset_password_with_token(reset_code, "another789")

        # Old password rejected, new password works
        with self.assertRaises(ValueError):
            self.auth_db.login_user("jordan@speech.org", "oldpass123")
        u_new, _ = self.auth_db.login_user("jordan@speech.org", "newpass456")
        self.assertEqual(u_new["id"], user["id"])

    def test_google_signin_requires_client_id(self):
        with patch.dict(os.environ, {"GOOGLE_CLIENT_ID": ""}):
            with self.assertRaises(RuntimeError):
                self.auth_db.login_or_register_google("fake-token")


if __name__ == '__main__':
    unittest.main()
