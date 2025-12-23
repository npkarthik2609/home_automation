import os
from datetime import datetime
from functools import wraps

from flask import Flask, request, jsonify
from pymongo import MongoClient
from dotenv import load_dotenv
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
from werkzeug.exceptions import BadRequest

load_dotenv()

app = Flask(__name__)

# Security headers via Talisman
csp = {"default-src": ["'self'"]}
Talisman(app, content_security_policy=csp,force_https=False)

# Rate limiter
limiter = Limiter(key_func=get_remote_address, default_limits=["1000 per day", "200 per hour"])
limiter.init_app(app)

# API Key configuration
API_KEY = os.getenv('API_KEY', 'sk-default-key-change-me')

# Mongo configuration
MONGO_URI = os.getenv('MONGO_URI', 'mongodb://mongodb:27017/')
DB_NAME = os.getenv('DB_NAME', 'home_automation')
COLLECTION_NAME = os.getenv('COLLECTION_NAME', 'sensor_data')

client = MongoClient(MONGO_URI)
db = client[DB_NAME]
collection = db[COLLECTION_NAME]

try:
    collection.create_index([('type', 1), ('time', -1)])
except Exception:
    pass

# Helper: validate API key
def require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        api_key = request.headers.get('X-API-Key') or request.args.get('api_key')
        if not api_key or api_key != API_KEY:
            return jsonify({'error': 'invalid or missing API key'}), 401
        return f(*args, **kwargs)
    return decorated

# Helper: validate document payload
def validate_document_payload(data):
    if not isinstance(data, dict):
        raise BadRequest("JSON body required")
    for field in ['id', 'type', 'value']:
        if field not in data:
            raise BadRequest(f"Missing required field: {field}")
    if not isinstance(data['type'], str):
        raise BadRequest("Field 'type' must be string")
    try:
        value = float(data['value'])
    except Exception:
        raise BadRequest("Field 'value' must be numeric")
    return {
        'id': str(data['id']),
        'type': data['type'],
        'value': value
    }

# Routes

@app.route('/api/health', methods=['GET'])
def health_check():
    """Health check endpoint."""
    try:
        client.admin.command('ping')
        return jsonify({'status': 'healthy', 'database': 'connected'}), 200
    except Exception:
        return jsonify({'status': 'unhealthy', 'database': 'disconnected'}), 500

@app.route('/api/documents', methods=['POST'])
@limiter.limit("60 per minute")
@require_api_key
def create_document():
    """Create a new sensor reading."""
    try:
        payload = request.get_json(silent=True)
        validated = validate_document_payload(payload)
        document = {
            'id': validated['id'],
            'type': validated['type'],
            'time': datetime.utcnow(),
            'value': validated['value']
        }
        result = collection.insert_one(document)
        return jsonify({
            'message': 'Document created',
            'inserted_id': str(result.inserted_id)
        }), 201
    except BadRequest as br:
        return jsonify({'error': str(br)}), 400
    except Exception:
        return jsonify({'error': 'Server error'}), 500

@app.route('/api/documents', methods=['GET'])
@require_api_key
def list_documents():
    """Get all documents with optional pagination."""
    try:
        limit = request.args.get('limit', default=100, type=int)
        skip = request.args.get('skip', default=0, type=int)
        
        docs = list(collection.find().sort('time', -1).skip(skip).limit(limit))
        for doc in docs:
            doc['_id'] = str(doc['_id'])
            doc['time'] = doc['time'].isoformat()
        
        total = collection.count_documents({})
        return jsonify({
            'total': total,
            'limit': limit,
            'skip': skip,
            'documents': docs
        }), 200
    except Exception:
        return jsonify({'error': 'Server error'}), 500

@app.route('/api/documents/<doc_id>', methods=['GET'])
@require_api_key
def get_document(doc_id):
    """Get a specific document by ID."""
    try:
        from bson import ObjectId
        doc = collection.find_one({'_id': ObjectId(doc_id)})
        if not doc:
            return jsonify({'error': 'Document not found'}), 404
        doc['_id'] = str(doc['_id'])
        doc['time'] = doc['time'].isoformat()
        return jsonify(doc), 200
    except Exception:
        return jsonify({'error': 'Invalid document ID'}), 400

@app.route('/api/documents/<doc_id>', methods=['PUT'])
@require_api_key
def update_document(doc_id):
    """Update a document."""
    try:
        from bson import ObjectId
        payload = request.get_json(silent=True)
        
        update_data = {}
        if 'value' in payload:
            update_data['value'] = float(payload['value'])
        if 'type' in payload:
            update_data['type'] = payload['type']
        if 'id' in payload:
            update_data['id'] = str(payload['id'])
        
        result = collection.update_one(
            {'_id': ObjectId(doc_id)},
            {'$set': update_data}
        )
        
        if result.matched_count == 0:
            return jsonify({'error': 'Document not found'}), 404
        
        return jsonify({'message': 'Document updated', 'modified_count': result.modified_count}), 200
    except Exception:
        return jsonify({'error': 'Server error'}), 500

@app.route('/api/documents/<doc_id>', methods=['DELETE'])
@require_api_key
def delete_document(doc_id):
    """Delete a document."""
    try:
        from bson import ObjectId
        result = collection.delete_one({'_id': ObjectId(doc_id)})
        
        if result.deleted_count == 0:
            return jsonify({'error': 'Document not found'}), 404
        
        return jsonify({'message': 'Document deleted'}), 200
    except Exception:
        return jsonify({'error': 'Server error'}), 500

@app.route('/api/latest', methods=['GET'])
@require_api_key
def get_all_latest():
    """Get the latest reading for each sensor type."""
    try:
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
            doc['time'] = doc['time'].isoformat()
        return jsonify(results), 200
    except Exception:
        return jsonify({'error': 'Server error'}), 500

@app.route('/api/latest/<sensor_type>', methods=['GET'])
@require_api_key
def get_latest_sensor(sensor_type):
    """Get latest reading for a specific sensor type."""
    try:
        doc = collection.find_one({'type': sensor_type}, sort=[('time', -1)])
        if not doc:
            return jsonify({'error': 'No data for sensor type'}), 404
        doc['_id'] = str(doc['_id'])
        doc['time'] = doc['time'].isoformat()
        return jsonify(doc), 200
    except Exception:
        return jsonify({'error': 'Server error'}), 500

@app.route('/api/sensor/<sensor_type>/history', methods=['GET'])
@require_api_key
def get_sensor_history(sensor_type):
    """Get history for a specific sensor type."""
    try:
        limit = request.args.get('limit', default=100, type=int)
        docs = list(collection.find({'type': sensor_type}).sort('time', -1).limit(limit))
        for doc in docs:
            doc['_id'] = str(doc['_id'])
            doc['time'] = doc['time'].isoformat()
        return jsonify(docs), 200
    except Exception:
        return jsonify({'error': 'Server error'}), 500

# Error handlers
@app.errorhandler(429)
def ratelimit_handler(e):
    return jsonify({'error': 'rate limit exceeded'}), 429

@app.errorhandler(404)
def not_found(e):
    return jsonify({'error': 'endpoint not found'}), 404

if __name__ == "__main__":
    app.run(host='0.0.0.0', port=5001)