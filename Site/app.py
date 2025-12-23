import os
from datetime import datetime

from flask import Flask, render_template
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__, template_folder="templates", static_folder="static")

# Mongo configuration
MONGO_URI = os.getenv('MONGO_URI', 'mongodb://mongodb:27017/')
DB_NAME = os.getenv('DB_NAME', 'home_automation')
COLLECTION_NAME = os.getenv('COLLECTION_NAME', 'sensor_data')

try:
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    client.admin.command('ping')
    db = client[DB_NAME]
    collection = db[COLLECTION_NAME]
    try:
        collection.create_index([('type', 1), ('time', -1)])
    except Exception:
        pass
except Exception as e:
    print(f"MongoDB connection failed: {e}")
    collection = None

@app.route('/')
def index():
    """Render dashboard with latest sensor data embedded in the page."""
    meters = []
    
    try:
        # Get latest reading for each sensor type
        pipeline = [
            {'$sort': {'time': -1}},
            {'$group': {
                '_id': '$type',
                'id': {'$first': '$id'},
                'type': {'$first': '$type'},
                'time': {'$first': '$time'},
                'value': {'$first': '$value'}
            }},
            {'$sort': {'time': -1}}
        ]
        results = list(collection.aggregate(pipeline))
        
        for doc in results:
            meters.append({
                'id': doc['id'],
                'type': doc['type'],
                'value': doc['value'],
                'time': doc['time'].isoformat() if isinstance(doc['time'], datetime) else str(doc['time'])
            })
    except Exception as e:
        print(f"Error fetching data: {e}")
    
    return render_template('index.html', meters=meters, db_connected=collection is not None)

@app.errorhandler(404)
def not_found(e):
    return render_template('index.html', meters=[], db_connected=bool(collection)), 404

if __name__ == "__main__":
    app.run(host='0.0.0.0', port=5000)