from flask import Flask, jsonify
from flask_cors import CORS
from data_fetch import fetch_pollution

app = Flask(__name__)
CORS(app)

@app.route("/api/pollution")
def pollution():
    return jsonify(fetch_pollution())

if __name__ == "__main__":
    app.run(port=8000, debug=True)