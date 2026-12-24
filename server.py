import http.server
import socketserver
import json
import speech_recognition as sr
import os
import dotenv
import auth_db

# Load .env environment variables (such as GEMINI_API_KEY)
dotenv.load_dotenv()

# Initialize SQLite database for Smart Speech Agent user accounts
auth_db.init_db()

PORT = 8080

class NoCacheHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        clean_path = self.path.split('?')[0]

        # REST API endpoint to fetch Smart Speech Agent auth configuration
        if clean_path == '/api/auth/config':
            google_client_id = os.environ.get('GOOGLE_CLIENT_ID', '').strip()
            response_data = json.dumps({
                "googleClientId": google_client_id,
                "googleEnabled": bool(google_client_id),
                "smtpEnabled": bool(os.environ.get('SMTP_HOST', '').strip()),
                "storage": "sqlite"
            }).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(response_data)))
            self.end_headers()
            self.wfile.write(response_data)
            return

        # REST API endpoint to verify active Smart Speech Agent session
        if clean_path == '/api/auth/me':
            auth_header = self.headers.get('Authorization', '')
            token = auth_header[7:].strip() if auth_header.startswith('Bearer ') else ''
            user = auth_db.get_user_by_session(token)
            if not user:
                res = json.dumps({"error": "Not authenticated"}).encode('utf-8')
                self.send_response(401)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(res)))
                self.end_headers()
                self.wfile.write(res)
                return
            res = json.dumps({"user": user}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(res)))
            self.end_headers()
            self.wfile.write(res)
            return

        return super().do_GET()

    def do_POST(self):
        clean_path = self.path.split('?')[0]

        # Smart Speech Agent SQLite Authentication Endpoints
        if clean_path == '/api/auth/register':
            try:
                length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                user, token = auth_db.register_user(
                    name=body.get('name', ''),
                    email=body.get('email', ''),
                    password=body.get('password', ''),
                    role=body.get('role', 'Orator / Competitor')
                )
                res = json.dumps({"success": True, "user": user, "token": token}).encode('utf-8')
                self.send_response(201)
            except Exception as e:
                res = json.dumps({"error": str(e)}).encode('utf-8')
                self.send_response(400)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(res)))
            self.end_headers()
            self.wfile.write(res)
            return

        elif clean_path == '/api/auth/login':
            try:
                length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                identifier = body.get('email') or body.get('identifier') or ''
                password = body.get('password', '')
                user, token = auth_db.login_user(identifier, password)
                res = json.dumps({"success": True, "user": user, "token": token}).encode('utf-8')
                self.send_response(200)
            except ValueError as e:
                res = json.dumps({"error": str(e)}).encode('utf-8')
                self.send_response(401)
            except Exception as e:
                res = json.dumps({"error": str(e)}).encode('utf-8')
                self.send_response(400)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(res)))
            self.end_headers()
            self.wfile.write(res)
            return

        elif clean_path == '/api/auth/logout':
            auth_header = self.headers.get('Authorization', '')
            token = auth_header[7:].strip() if auth_header.startswith('Bearer ') else ''
            auth_db.logout_session(token)
            res = json.dumps({"success": True}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(res)))
            self.end_headers()
            self.wfile.write(res)
            return

        elif clean_path == '/api/auth/forgot-password':
            try:
                length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                result = auth_db.create_password_reset_token(body.get('email', ''))
                payload = {
                    "success": True,
                    "emailSent": result["emailSent"],
                    "message": (
                        "If an account exists for that email, a reset code has been sent."
                        if result["emailSent"]
                        else "If an account exists for that email, a local reset code has been generated below."
                    )
                }
                if result.get("resetToken"):
                    payload["resetToken"] = result["resetToken"]
                res = json.dumps(payload).encode('utf-8')
                self.send_response(200)
            except Exception as e:
                res = json.dumps({"error": str(e)}).encode('utf-8')
                self.send_response(400)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(res)))
            self.end_headers()
            self.wfile.write(res)
            return

        elif clean_path == '/api/auth/reset-password':
            try:
                length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                user, token = auth_db.reset_password_with_token(
                    token=body.get('token', ''),
                    new_password=body.get('newPassword', '')
                )
                res = json.dumps({"success": True, "user": user, "token": token}).encode('utf-8')
                self.send_response(200)
            except Exception as e:
                res = json.dumps({"error": str(e)}).encode('utf-8')
                self.send_response(400)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(res)))
            self.end_headers()
            self.wfile.write(res)
            return

        elif clean_path == '/api/auth/google':
            try:
                length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                user, token = auth_db.login_or_register_google(body.get('credential', ''))
                res = json.dumps({"success": True, "user": user, "token": token}).encode('utf-8')
                self.send_response(200)
            except RuntimeError as e:
                res = json.dumps({"error": str(e)}).encode('utf-8')
                self.send_response(501)
            except Exception as e:
                res = json.dumps({"error": str(e)}).encode('utf-8')
                self.send_response(401)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(res)))
            self.end_headers()
            self.wfile.write(res)
            return

        elif self.path == '/transcribe':
            try:
                # Read content length
                content_length = int(self.headers['Content-Length'])
                post_data = self.rfile.read(content_length)

                # Write to temp file in current directory
                temp_filename = "temp_transcribe.wav"
                with open(temp_filename, "wb") as f:
                    f.write(post_data)

                # Initialize SpeechRecognition
                r = sr.Recognizer()
                with sr.AudioFile(temp_filename) as source:
                    audio = r.record(source)
                
                # Transcribe using Google's free API, falling back to PocketSphinx offline STT engine
                text = ""
                try:
                    text = r.recognize_google(audio)
                except Exception as e1:
                    try:
                        text = r.recognize_sphinx(audio)
                    except Exception as e2:
                        print(f"STT recognition note: {e1} | {e2}")
                        text = ""

                # Delete temp file
                if os.path.exists(temp_filename):
                    os.remove(temp_filename)

                # Send response
                response_data = json.dumps({"transcript": text}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(response_data)))
                self.end_headers()
                self.wfile.write(response_data)
            except Exception as e:
                # Handle general error
                response_data = json.dumps({"error": str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(response_data)))
                self.end_headers()
                self.wfile.write(response_data)
        elif self.path == '/analyze-emotions':
            try:
                # Read content length
                content_length = int(self.headers['Content-Length'])
                post_data = self.rfile.read(content_length)

                # Decode request payload
                request_data = json.loads(post_data.decode('utf-8'))
                transcript = request_data.get('transcript', '')
                event_type = request_data.get('event', 'oratory')

                # Import and call Agentic AI
                import agentic_ai
                result = agentic_ai.analyze_speech_emotions(transcript, event_type)

                # Send response
                response_data = json.dumps(result).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(response_data)))
                self.end_headers()
                self.wfile.write(response_data)
            except Exception as e:
                # Handle general error
                response_data = json.dumps({"error": str(e)}).encode('utf-8')
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(response_data)))
                self.end_headers()
                self.wfile.write(response_data)
        else:
            self.send_response(404)
            self.end_headers()

if __name__ == '__main__':
    socketserver.TCPServer.allow_reuse_address = True
    ports_to_try = [int(os.environ.get("PORT", 8080)), 8080, 8000, 8085, 9000]
    httpd = None
    for port in ports_to_try:
        try:
            httpd = socketserver.TCPServer(("127.0.0.1", port), NoCacheHTTPRequestHandler)
            PORT = port
            break
        except OSError:
            continue
    if httpd:
        print(f"Serving at port {PORT} with caching disabled, /transcribe, and /analyze-emotions POST endpoints ready...")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nServer stopped.")
    else:
        print("Error: Could not bind to any port.")
