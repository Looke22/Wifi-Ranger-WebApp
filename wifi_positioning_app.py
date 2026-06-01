from flask import Flask, render_template, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import IntegrityError
from datetime import datetime
import json
import os
import re
import uuid

app = Flask(__name__)
CORS(app)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///positioning.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads', 'floorplans')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

db = SQLAlchemy(app)

position_filters = {}
current_method = 'weighted_least_squares'


def normalize_mac(mac):
    if not mac:
        return None
    cleaned = re.sub(r'[^0-9A-Fa-f]', '', str(mac))
    if len(cleaned) != 12:
        return None
    cleaned = cleaned.upper()
    return ':'.join(cleaned[i:i + 2] for i in range(0, 12, 2))


def migrate_db():
    import sqlite3
    db_path = os.path.join(BASE_DIR, 'instance', 'positioning.db')
    if not os.path.exists(db_path):
        return
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute('PRAGMA table_info(building)')
    columns = {row[1] for row in cursor.fetchall()}
    additions = [
        ('workspace_mode', "VARCHAR(20) DEFAULT 'draw'"),
        ('floor_plan_file', 'VARCHAR(255)'),
        ('floor_plan_meta', 'TEXT'),
        ('trilateration_method', "VARCHAR(50) DEFAULT 'weighted_least_squares'"),
    ]
    for col, col_type in additions:
        if col not in columns:
            cursor.execute(f'ALTER TABLE building ADD COLUMN {col} {col_type}')
    conn.commit()
    conn.close()


def get_or_create_building():
    building = Building.query.first()
    if not building:
        building = Building(
            name='Default',
            width=20,
            height=20,
            scale=20.0,
            layout='[]',
            workspace_mode='draw',
            trilateration_method='weighted_least_squares',
        )
        db.session.add(building)
        db.session.commit()
    return building


def parse_floor_plan_meta(building):
    if not building.floor_plan_meta:
        return {}
    try:
        return json.loads(building.floor_plan_meta)
    except (json.JSONDecodeError, TypeError):
        return {}


def load_current_method():
    global current_method
    building = Building.query.first()
    if building and building.trilateration_method:
        current_method = building.trilateration_method


def save_current_method(method):
    global current_method
    current_method = method
    building = get_or_create_building()
    building.trilateration_method = method
    db.session.commit()


def validate_coords(x, y):
    try:
        x, y = float(x), float(y)
    except (TypeError, ValueError):
        return False, 'Invalid coordinates'
    if x < 0 or y < 0:
        return False, 'Coordinates must be non-negative'
    return True, (x, y)


def validate_building_dims(width, height, scale):
    try:
        width, height, scale = float(width), float(height), float(scale)
    except (TypeError, ValueError):
        return False, 'Invalid building dimensions'
    if width <= 0 or height <= 0 or scale <= 0:
        return False, 'Dimensions and scale must be positive'
    return True, (width, height, scale)


class AccessPoint(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    mac_address = db.Column(db.String(17), unique=True, nullable=False)
    ssid = db.Column(db.String(100))
    x = db.Column(db.Float, nullable=False)
    y = db.Column(db.Float, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id,
            'mac_address': self.mac_address,
            'ssid': self.ssid,
            'x': self.x,
            'y': self.y,
        }


class Building(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    width = db.Column(db.Float, nullable=False)
    height = db.Column(db.Float, nullable=False)
    scale = db.Column(db.Float, default=10.0)
    layout = db.Column(db.Text)
    workspace_mode = db.Column(db.String(20), default='draw')
    floor_plan_file = db.Column(db.String(255))
    floor_plan_meta = db.Column(db.Text)
    trilateration_method = db.Column(db.String(50), default='weighted_least_squares')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        meta = parse_floor_plan_meta(self)
        return {
            'id': self.id,
            'name': self.name,
            'width': self.width,
            'height': self.height,
            'scale': self.scale,
            'layout': json.loads(self.layout) if self.layout else [],
            'workspace_mode': self.workspace_mode or 'draw',
            'has_floor_plan': bool(self.floor_plan_file),
            'floor_plan_meta': meta,
            'floor_plan_calibrated': meta.get('calibrated', False),
        }


class PositionMeasurement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    x = db.Column(db.Float)
    y = db.Column(db.Float)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    measurements = db.Column(db.Text)


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/access-points', methods=['GET'])
def get_access_points():
    return jsonify([ap.to_dict() for ap in AccessPoint.query.all()])


@app.route('/api/access-points', methods=['POST'])
def add_access_point():
    data = request.json or {}
    mac = normalize_mac(data.get('mac_address', ''))
    if not mac:
        return jsonify({'error': 'Invalid MAC address format'}), 400

    ok, result = validate_coords(data.get('x'), data.get('y'))
    if not ok:
        return jsonify({'error': result}), 400
    x, y = result

    ap = AccessPoint(mac_address=mac, ssid=data.get('ssid', ''), x=x, y=y)
    try:
        db.session.add(ap)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'error': 'An access point with this MAC already exists'}), 409
    return jsonify(ap.to_dict()), 201


@app.route('/api/access-points/<int:ap_id>', methods=['PUT'])
def update_access_point(ap_id):
    ap = AccessPoint.query.get_or_404(ap_id)
    data = request.json or {}

    if 'mac_address' in data:
        mac = normalize_mac(data['mac_address'])
        if not mac:
            return jsonify({'error': 'Invalid MAC address format'}), 400
        ap.mac_address = mac

    if 'ssid' in data:
        ap.ssid = data['ssid']

    if 'x' in data or 'y' in data:
        ok, result = validate_coords(data.get('x', ap.x), data.get('y', ap.y))
        if not ok:
            return jsonify({'error': result}), 400
        ap.x, ap.y = result

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'error': 'An access point with this MAC already exists'}), 409
    return jsonify(ap.to_dict())


@app.route('/api/access-points/<int:ap_id>', methods=['DELETE'])
def delete_access_point(ap_id):
    ap = AccessPoint.query.get_or_404(ap_id)
    db.session.delete(ap)
    db.session.commit()
    return '', 204


@app.route('/api/building', methods=['GET'])
def get_building():
    return jsonify(get_or_create_building().to_dict())


@app.route('/api/building', methods=['PUT'])
def update_building():
    building = get_or_create_building()
    data = request.json or {}

    if 'name' in data:
        building.name = data['name']

    if any(k in data for k in ('width', 'height', 'scale')):
        ok, result = validate_building_dims(
            data.get('width', building.width),
            data.get('height', building.height),
            data.get('scale', building.scale),
        )
        if not ok:
            return jsonify({'error': result}), 400
        building.width, building.height, building.scale = result

    if 'layout' in data:
        building.layout = json.dumps(data['layout'])

    if 'workspace_mode' in data and data['workspace_mode'] in ('draw', 'floorplan'):
        building.workspace_mode = data['workspace_mode']

    if 'calibration' in data:
        cal = data['calibration']
        meta = parse_floor_plan_meta(building)
        line = cal.get('calibration_line', {})
        length_m = float(cal.get('calibration_length_m', 0))
        x1, y1 = float(line.get('x1', 0)), float(line.get('y1', 0))
        x2, y2 = float(line.get('x2', 0)), float(line.get('y2', 0))
        pixel_len = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        if pixel_len < 1 or length_m <= 0:
            return jsonify({'error': 'Invalid calibration line or length'}), 400

        meters_per_pixel = length_m / pixel_len
        img_w = meta.get('image_width_px', building.width / meters_per_pixel)
        img_h = meta.get('image_height_px', building.height / meters_per_pixel)

        building.width = img_w * meters_per_pixel
        building.height = img_h * meters_per_pixel
        building.scale = 1.0 / meters_per_pixel

        meta['calibrated'] = True
        meta['calibration_line'] = line
        meta['calibration_length_m'] = length_m
        meta['meters_per_pixel'] = meters_per_pixel
        building.floor_plan_meta = json.dumps(meta)

    db.session.commit()
    return jsonify(building.to_dict())


@app.route('/api/building/floor-plan', methods=['POST'])
def upload_floor_plan():
    building = get_or_create_building()

    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400

    file = request.files['file']
    if not file.filename:
        return jsonify({'error': 'No file selected'}), 400

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in ('.png', '.jpg', '.jpeg'):
        return jsonify({'error': 'Only PNG and JPEG images are supported'}), 400

    if building.floor_plan_file:
        old_path = os.path.join(UPLOAD_FOLDER, building.floor_plan_file)
        if os.path.exists(old_path):
            os.remove(old_path)

    filename = f'{uuid.uuid4().hex}{ext}'
    file.save(os.path.join(UPLOAD_FOLDER, filename))

    try:
        img_w = int(request.form.get('image_width_px', 0))
        img_h = int(request.form.get('image_height_px', 0))
    except ValueError:
        img_w, img_h = 0, 0

    if img_w <= 0 or img_h <= 0:
        return jsonify({'error': 'Image dimensions required'}), 400

    building.floor_plan_file = filename
    building.workspace_mode = 'floorplan'
    building.floor_plan_meta = json.dumps({
        'image_width_px': img_w,
        'image_height_px': img_h,
        'calibrated': False,
    })
    building.width = img_w
    building.height = img_h
    building.scale = 1.0

    db.session.commit()
    return jsonify(building.to_dict())


@app.route('/api/building/floor-plan', methods=['GET'])
def get_floor_plan_image():
    building = get_or_create_building()
    if not building.floor_plan_file:
        return jsonify({'error': 'No floor plan uploaded'}), 404
    return send_from_directory(UPLOAD_FOLDER, building.floor_plan_file)


@app.route('/api/building/floor-plan', methods=['DELETE'])
def delete_floor_plan():
    building = get_or_create_building()
    if building.floor_plan_file:
        path = os.path.join(UPLOAD_FOLDER, building.floor_plan_file)
        if os.path.exists(path):
            os.remove(path)
    building.floor_plan_file = None
    building.floor_plan_meta = None
    db.session.commit()
    return jsonify(building.to_dict())


@app.route('/api/measurements', methods=['POST'])
def receive_measurements():
    global position_filters

    data = request.json or {}
    device_name = data.get('device_name', 'Unknown Device')
    measurements = data.get('measurements', [])

    ap_positions = []
    for m in measurements:
        mac = normalize_mac(m.get('mac', ''))
        if not mac:
            continue
        ap = AccessPoint.query.filter_by(mac_address=mac).first()
        if ap:
            ap_positions.append({
                'x': ap.x,
                'y': ap.y,
                'distance': m['distance'],
            })

    if len(ap_positions) < 3:
        return jsonify({
            'success': False,
            'error': 'Need at least 3 access points',
            'ap_count': len(ap_positions),
        }), 400

    from trilateration_module import calculate_position, PositionFilter, filter_outliers

    ap_positions = filter_outliers(ap_positions)

    if len(ap_positions) < 3:
        return jsonify({
            'success': False,
            'error': 'Need at least 3 valid access points after filtering',
            'ap_count': len(ap_positions),
        }), 400

    method = current_method

    if method == 'moving_average':
        if device_name not in position_filters:
            position_filters[device_name] = PositionFilter(
                window_size=5,
                base_method='weighted_least_squares',
            )
        position = position_filters[device_name].calculate_position(ap_positions)
    else:
        position = calculate_position(ap_positions, method=method)

    if position is None:
        return jsonify({
            'success': False,
            'error': 'Position calculation failed',
            'ap_count': len(ap_positions),
        }), 400

    measurement = PositionMeasurement(
        x=position['x'],
        y=position['y'],
        measurements=json.dumps({
            'device_name': device_name,
            'measurements': measurements,
            'method': method,
            'confidence': position.get('confidence', 0),
        }),
    )
    db.session.add(measurement)
    db.session.commit()

    return jsonify({
        'success': True,
        'device_name': device_name,
        'ap_count': len(ap_positions),
        'method': method,
    })


@app.route('/api/position/latest', methods=['GET'])
def get_latest_position():
    latest = PositionMeasurement.query.order_by(
        PositionMeasurement.timestamp.desc(),
    ).first()
    if not latest:
        return jsonify({'error': 'No measurements yet'}), 404

    meta = {}
    if latest.measurements:
        try:
            meta = json.loads(latest.measurements)
        except (json.JSONDecodeError, TypeError):
            pass

    return jsonify({
        'x': latest.x,
        'y': latest.y,
        'timestamp': latest.timestamp.isoformat(),
        'device_name': meta.get('device_name'),
        'method': meta.get('method'),
        'confidence': meta.get('confidence'),
    })


@app.route('/api/positions/latest', methods=['GET'])
def get_latest_positions():
    """Return the most recent position for every device that has reported."""
    rows = PositionMeasurement.query.order_by(
        PositionMeasurement.timestamp.desc(),
    ).all()

    seen = {}
    for row in rows:
        meta = {}
        if row.measurements:
            try:
                meta = json.loads(row.measurements)
            except (json.JSONDecodeError, TypeError):
                meta = {}
        if not isinstance(meta, dict):
            meta = {}
        device_name = meta.get('device_name') or 'Unknown Device'
        if device_name in seen:
            continue
        seen[device_name] = {
            'device_name': device_name,
            'x': row.x,
            'y': row.y,
            'timestamp': row.timestamp.isoformat(),
            'method': meta.get('method'),
            'confidence': meta.get('confidence'),
        }

    return jsonify(list(seen.values()))


@app.route('/api/positions', methods=['DELETE'])
def clear_positions():
    """Clear stored positions. Pass ?device_name=... to clear a single device."""
    global position_filters

    device_name = request.args.get('device_name')
    if device_name:
        for row in PositionMeasurement.query.all():
            try:
                meta = json.loads(row.measurements) if row.measurements else {}
            except (json.JSONDecodeError, TypeError):
                meta = {}
            if not isinstance(meta, dict):
                meta = {}
            if (meta.get('device_name') or 'Unknown Device') == device_name:
                db.session.delete(row)
        position_filters.pop(device_name, None)
    else:
        PositionMeasurement.query.delete()
        position_filters.clear()

    db.session.commit()
    return '', 204


@app.route('/api/method', methods=['GET'])
def get_method():
    return jsonify({
        'method': current_method,
        'available_methods': [
            {
                'id': 'weighted_least_squares',
                'name': 'Weighted Least Squares',
                'description': 'Best for general use. Robust and accurate with 3+ APs.',
                'pros': 'Handles errors well, weights closer APs more',
                'cons': 'Slightly slower than geometric',
            },
            {
                'id': 'geometric',
                'name': 'Pure Geometric',
                'description': 'Fast solution; uses geometric trilateration with 3 APs, falls back to weighted least squares with more.',
                'pros': 'Very fast with 3 APs',
                'cons': 'Sensitive to measurement errors with exactly 3 APs',
            },
            {
                'id': 'moving_average',
                'name': 'Moving Average Filter',
                'description': 'Smooths position over time. Best for real-time tracking.',
                'pros': 'Very smooth, eliminates jitter',
                'cons': 'Slight lag when moving quickly',
            },
        ],
    })


@app.route('/api/method', methods=['PUT'])
def set_method():
    global position_filters

    data = request.json or {}
    new_method = data.get('method')
    valid_methods = ['weighted_least_squares', 'geometric', 'moving_average']

    if new_method not in valid_methods:
        return jsonify({
            'success': False,
            'error': f'Invalid method. Must be one of: {valid_methods}',
        }), 400

    if new_method != current_method:
        position_filters.clear()

    save_current_method(new_method)

    return jsonify({'success': True, 'method': current_method})


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        migrate_db()
        load_current_method()
    debug = os.environ.get('FLASK_DEBUG', '1') == '1'
    app.run(debug=debug, host='0.0.0.0', port=5001)
