"""Railway start command: set up the page shell, then run the app.

    python3 start.py --server.port 8080 --server.address 0.0.0.0

og_patch puts the share-card tags, Google's verification tag and the Noize
icons into Streamlit's static files. app.py also calls it, but only once a
visitor opens the site; running it here means they are in place before the
server answers its first request after each deploy. Any arguments are passed
straight to `streamlit run`.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    import og_patch
    og_patch.patch()
except Exception as e:  # never block the app from starting
    print(f"[START] page setup skipped: {e}", flush=True)

app = "app.py" if os.path.samefile(os.getcwd(), HERE) else os.path.join(HERE, "app.py")
os.execv(sys.executable, [sys.executable, "-m", "streamlit", "run", app, *sys.argv[1:]])
