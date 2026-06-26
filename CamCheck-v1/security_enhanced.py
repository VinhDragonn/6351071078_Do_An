# -*- coding: utf-8 -*-
"""
Enhanced Security Module for CamCheck
JWT Authentication + Two-Factor Authentication + Advanced Security
"""

import jwt
import pyotp
import qrcode
import io
import base64
from datetime import datetime, timedelta
from functools import wraps
from flask import request, jsonify, current_app
from passlib.hash import bcrypt
import redis
import json
import logging

logger = logging.getLogger(__name__)

class EnhancedSecurity:
    def __init__(self, app=None, redis_url='redis://localhost:6379/0'):
        self.app = app
        self.redis_client = None
        if app:
            self.init_app(app, redis_url)
    
    def init_app(self, app, redis_url='redis://localhost:6379/0'):
        """Initialize security module with Flask app"""
        self.app = app
        self.secret_key = app.config.get('SECRET_KEY', 'your-secret-key')
        self.jwt_expiry = app.config.get('JWT_EXPIRY_HOURS', 24)

        redis_disabled = (not redis_url) or str(redis_url).strip().lower() in {'disabled', 'none', 'false'}
        if redis_disabled:
            logger.info("Redis is disabled. Security cache/rate-limit will run in fallback mode.")
            self.redis_client = None
            return
        
        # Initialize Redis for caching and rate limiting
        try:
            self.redis_client = redis.from_url(redis_url, decode_responses=True)
            self.redis_client.ping()
            logger.info("✅ Redis connected successfully")
        except Exception as e:
            logger.warning(f"⚠️ Redis connection failed: {e}")
            self.redis_client = None
    
    def generate_password_hash(self, password):
        """Generate secure password hash"""
        return bcrypt.hash(password)
    
    def verify_password(self, password, hashed):
        """Verify password against hash"""
        return bcrypt.verify(password, hashed)
    
    def generate_jwt_token(self, user_id, username, role, permissions=None):
        """Generate JWT access token"""
        payload = {
            'user_id': user_id,
            'username': username,
            'role': role,
            'permissions': permissions or [],
            'iat': datetime.utcnow(),
            'exp': datetime.utcnow() + timedelta(hours=self.jwt_expiry)
        }
        return jwt.encode(payload, self.secret_key, algorithm='HS256')
    
    def verify_jwt_token(self, token):
        """Verify and decode JWT token"""
        try:
            payload = jwt.decode(token, self.secret_key, algorithms=['HS256'])
            return payload
        except jwt.ExpiredSignatureError:
            return None
        except jwt.InvalidTokenError:
            return None
    
    def generate_2fa_secret(self, username):
        """Generate TOTP secret for 2FA"""
        secret = pyotp.random_base32()
        
        # Store in Redis with expiry
        if self.redis_client:
            key = f"2fa_secret:{username}"
            self.redis_client.setex(key, 3600, secret)  # 1 hour expiry
        
        return secret
    
    def verify_2fa_token(self, secret, token):
        """Verify TOTP token"""
        totp = pyotp.TOTP(secret)
        return totp.verify(token, valid_window=1)
    
    def generate_qr_code(self, username, secret):
        """Generate QR code for 2FA setup"""
        totp_uri = pyotp.totp.TOTP(secret).provisioning_uri(
            name=username,
            issuer_name="CamCheck Security"
        )
        
        qr = qrcode.QRCode(version=1, box_size=10, border=5)
        qr.add_data(totp_uri)
        qr.make(fit=True)
        
        img = qr.make_image(fill_color="black", back_color="white")
        
        # Convert to base64 for web display
        buffer = io.BytesIO()
        img.save(buffer, format='PNG')
        img_str = base64.b64encode(buffer.getvalue()).decode()
        
        return f"data:image/png;base64,{img_str}"
    
    def rate_limit_check(self, key, limit=5, window=300):
        """Check rate limiting"""
        if not self.redis_client:
            return True
        
        current = self.redis_client.get(key)
        if current is None:
            self.redis_client.setex(key, window, 1)
            return True
        
        if int(current) >= limit:
            return False
        
        self.redis_client.incr(key)
        return True
    
    def log_security_event(self, event_type, user_id, details):
        """Log security events"""
        event = {
            'timestamp': datetime.utcnow().isoformat(),
            'event_type': event_type,
            'user_id': user_id,
            'details': details,
            'ip_address': request.remote_addr if request else None
        }
        
        if self.redis_client:
            key = f"security_events:{datetime.utcnow().strftime('%Y-%m-%d')}"
            self.redis_client.lpush(key, json.dumps(event))
            self.redis_client.expire(key, 86400 * 30)  # Keep 30 days
        
        logger.info(f"Security Event: {event_type} - User: {user_id} - {details}")

# Decorators for authentication
def jwt_required(f):
    """JWT Authentication Decorator"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        token = None
        
        # Check token in header
        if 'Authorization' in request.headers:
            auth_header = request.headers['Authorization']
            try:
                token = auth_header.split(" ")[1]  # Bearer <token>
            except IndexError:
                return jsonify({'success': False, 'message': 'Invalid token format'}), 401
        
        if not token:
            return jsonify({'success': False, 'message': 'Token is missing'}), 401
        
        # Verify token
        security = current_app.extensions.get('security')
        if not security:
            return jsonify({'success': False, 'message': 'Security not initialized'}), 500
        
        payload = security.verify_jwt_token(token)
        if not payload:
            return jsonify({'success': False, 'message': 'Token is invalid or expired'}), 401
        
        # Add user info to request context
        request.current_user = payload
        
        return f(*args, **kwargs)
    
    return decorated_function

def role_required(*allowed_roles):
    """Role-based Access Control Decorator"""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not hasattr(request, 'current_user'):
                return jsonify({'success': False, 'message': 'Authentication required'}), 401
            
            user_role = request.current_user.get('role')
            if user_role not in allowed_roles:
                return jsonify({'success': False, 'message': 'Insufficient permissions'}), 403
            
            return f(*args, **kwargs)
        
        return decorated_function
    return decorator

def rate_limit(limit=5, window=300):
    """Rate Limiting Decorator"""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            security = current_app.extensions.get('security')
            if not security:
                return f(*args, **kwargs)
            
            key = f"rate_limit:{request.endpoint}:{request.remote_addr}"
            if not security.rate_limit_check(key, limit, window):
                return jsonify({
                    'success': False, 
                    'message': f'Rate limit exceeded. Try again in {window} seconds.'
                }), 429
            
            return f(*args, **kwargs)
        
        return decorated_function
    return decorator

# Initialize security instance
security_manager = EnhancedSecurity()
