# -*- coding: utf-8 -*-
"""
Redis Caching Layer for CamCheck
Performance optimization with intelligent caching
"""

import redis
import json
import pickle
import logging
import os
from datetime import datetime, timedelta
from typing import Any, Optional, List, Dict
import numpy as np
import hashlib

logger = logging.getLogger(__name__)

class RedisCache:
    def __init__(self, redis_url='disabled', prefix='camcheck'):
        self.redis_url = redis_url
        self.prefix = prefix
        self.redis_client = None
        self.connected = False

        if not self.redis_url or str(self.redis_url).strip().lower() in {"disabled", "none", "false"}:
            logger.info("ℹ️ Redis disabled via REDIS_URL")
        else:
            self._connect()
    
    def _connect(self):
        """Connect to Redis"""
        try:
            self.redis_client = redis.from_url(
                self.redis_url, 
                decode_responses=False,  # Handle binary data
                socket_timeout=5,
                socket_connect_timeout=5
            )
            self.redis_client.ping()
            self.connected = True
            logger.info("✅ Redis connected successfully")
        except Exception as e:
            logger.error(f"❌ Redis connection failed: {e}")
            self.connected = False
    
    def _make_key(self, key: str) -> str:
        """Create prefixed key"""
        return f"{self.prefix}:{key}"
    
    def _serialize(self, data: Any) -> bytes:
        """Serialize data for Redis storage"""
        if isinstance(data, (list, dict, str, int, float, bool)):
            return json.dumps(data).encode('utf-8')
        elif isinstance(data, np.ndarray):
            return pickle.dumps(data)
        else:
            return pickle.dumps(data)
    
    def _deserialize(self, data: bytes) -> Any:
        """Deserialize data from Redis"""
        try:
            # Try JSON first
            return json.loads(data.decode('utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Fall back to pickle
            return pickle.loads(data)
    
    def set(self, key: str, value: Any, expiry: Optional[int] = None) -> bool:
        """Set value in cache"""
        if not self.connected:
            return False
        
        try:
            serialized = self._serialize(value)
            redis_key = self._make_key(key)
            
            if expiry:
                return self.redis_client.setex(redis_key, expiry, serialized)
            else:
                return self.redis_client.set(redis_key, serialized)
        except Exception as e:
            logger.error(f"❌ Cache set error: {e}")
            return False
    
    def get(self, key: str) -> Optional[Any]:
        """Get value from cache"""
        if not self.connected:
            return None
        
        try:
            redis_key = self._make_key(key)
            data = self.redis_client.get(redis_key)
            
            if data is None:
                return None
            
            return self._deserialize(data)
        except Exception as e:
            logger.error(f"❌ Cache get error: {e}")
            return None
    
    def delete(self, key: str) -> bool:
        """Delete key from cache"""
        if not self.connected:
            return False
        
        try:
            redis_key = self._make_key(key)
            return bool(self.redis_client.delete(redis_key))
        except Exception as e:
            logger.error(f"❌ Cache delete error: {e}")
            return False
    
    def exists(self, key: str) -> bool:
        """Check if key exists"""
        if not self.connected:
            return False
        
        try:
            redis_key = self._make_key(key)
            return bool(self.redis_client.exists(redis_key))
        except Exception as e:
            logger.error(f"❌ Cache exists error: {e}")
            return False
    
    def expire(self, key: str, seconds: int) -> bool:
        """Set expiry for existing key"""
        if not self.connected:
            return False
        
        try:
            redis_key = self._make_key(key)
            return bool(self.redis_client.expire(redis_key, seconds))
        except Exception as e:
            logger.error(f"❌ Cache expire error: {e}")
            return False
    
    def increment(self, key: str, amount: int = 1) -> Optional[int]:
        """Increment counter"""
        if not self.connected:
            return None
        
        try:
            redis_key = self._make_key(key)
            return self.redis_client.incr(redis_key, amount)
        except Exception as e:
            logger.error(f"❌ Cache increment error: {e}")
            return None
    
    def add_to_set(self, key: str, *values) -> bool:
        """Add values to a set"""
        if not self.connected:
            return False
        
        try:
            redis_key = self._make_key(key)
            serialized_values = [self._serialize(v) for v in values]
            return bool(self.redis_client.sadd(redis_key, *serialized_values))
        except Exception as e:
            logger.error(f"❌ Cache set add error: {e}")
            return False
    
    def get_set_members(self, key: str) -> List[Any]:
        """Get all members of a set"""
        if not self.connected:
            return []
        
        try:
            redis_key = self._make_key(key)
            members = self.redis_client.smembers(redis_key)
            return [self._deserialize(m) for m in members]
        except Exception as e:
            logger.error(f"❌ Cache set get error: {e}")
            return []
    
    def remove_from_set(self, key: str, *values) -> bool:
        """Remove values from a set"""
        if not self.connected:
            return False
        
        try:
            redis_key = self._make_key(key)
            serialized_values = [self._serialize(v) for v in values]
            return bool(self.redis_client.srem(redis_key, *serialized_values))
        except Exception as e:
            logger.error(f"❌ Cache set remove error: {e}")
            return False

class CamCheckCacheManager:
    """Specialized cache manager for CamCheck"""
    
    def __init__(self, redis_url='disabled'):
        self.cache = RedisCache(redis_url)
        
        # Cache TTL settings (seconds)
        self.face_encoding_ttl = 3600 * 24  # 24 hours
        self.session_ttl = 3600 * 2  # 2 hours
        self.kpi_ttl = 300  # 5 minutes
        self.employee_ttl = 3600  # 1 hour
        self.rate_limit_ttl = 300  # 5 minutes
    
    def cache_face_encodings(self, employee_code: str, encoding: np.ndarray):
        """Cache face encoding for employee"""
        key = f"face_encoding:{employee_code}"
        self.cache.set(key, encoding, self.face_encoding_ttl)
    
    def get_face_encoding(self, employee_code: str) -> Optional[np.ndarray]:
        """Get cached face encoding"""
        key = f"face_encoding:{employee_code}"
        return self.cache.get(key)
    
    def cache_employee_info(self, employee_code: str, info: Dict):
        """Cache employee information"""
        key = f"employee_info:{employee_code}"
        self.cache.set(key, info, self.employee_ttl)
    
    def get_employee_info(self, employee_code: str) -> Optional[Dict]:
        """Get cached employee information"""
        key = f"employee_info:{employee_code}"
        return self.cache.get(key)
    
    def cache_kpi_data(self, cache_key: str, kpi_data: Dict):
        """Cache KPI dashboard data"""
        key = f"kpi:{cache_key}"
        self.cache.set(key, kpi_data, self.kpi_ttl)
    
    def get_kpi_data(self, cache_key: str) -> Optional[Dict]:
        """Get cached KPI data"""
        key = f"kpi:{cache_key}"
        return self.cache.get(key)
    
    def cache_session_data(self, session_id: str, data: Dict):
        """Cache session data"""
        key = f"session:{session_id}"
        self.cache.set(key, data, self.session_ttl)
    
    def get_session_data(self, session_id: str) -> Optional[Dict]:
        """Get cached session data"""
        key = f"session:{session_id}"
        return self.cache.get(key)
    
    def rate_limit_check(self, identifier: str, limit: int = 5) -> bool:
        """Check rate limit"""
        key = f"rate_limit:{identifier}"
        
        current = self.cache.get(key)
        if current is None:
            self.cache.set(key, 1, self.rate_limit_ttl)
            return True
        
        if current >= limit:
            return False
        
        self.cache.set(key, current + 1, self.rate_limit_ttl)
        return True
    
    def cache_user_permissions(self, user_id: str, permissions: List[str]):
        """Cache user permissions"""
        key = f"permissions:{user_id}"
        self.cache.set(key, permissions, self.session_ttl)
    
    def get_user_permissions(self, user_id: str) -> Optional[List[str]]:
        """Get cached user permissions"""
        key = f"permissions:{user_id}"
        return self.cache.get(key)
    
    def add_to_active_users(self, user_id: str, user_info: Dict):
        """Add user to active users set"""
        key = "active_users"
        self.cache.add_to_set(key, user_id)
        # Cache user info separately
        self.cache.set(f"active_user:{user_id}", user_info, self.session_ttl)
    
    def remove_from_active_users(self, user_id: str):
        """Remove user from active users"""
        key = "active_users"
        self.cache.remove_from_set(key, user_id)
        self.cache.delete(f"active_user:{user_id}")
    
    def get_active_users(self) -> List[Dict]:
        """Get all active users"""
        user_ids = self.cache.get_set_members("active_users")
        active_users = []
        
        for user_id in user_ids:
            user_info = self.cache.get(f"active_user:{user_id}")
            if user_info:
                active_users.append(user_info)
        
        return active_users
    
    def cache_scan_cooldown(self, employee_code: str):
        """Set scan cooldown for employee"""
        key = f"scan_cooldown:{employee_code}"
        self.cache.set(key, datetime.utcnow().isoformat(), 10)  # 10 seconds
    
    def is_scan_cooldown(self, employee_code: str) -> bool:
        """Check if employee is in cooldown period"""
        key = f"scan_cooldown:{employee_code}"
        return self.cache.exists(key)
    
    def cache_face_analysis_result(self, image_hash: str, result: Dict):
        """Cache face analysis result"""
        key = f"face_analysis:{image_hash}"
        self.cache.set(key, result, self.kpi_ttl)
    
    def get_face_analysis_result(self, image_hash: str) -> Optional[Dict]:
        """Get cached face analysis result"""
        key = f"face_analysis:{image_hash}"
        return self.cache.get(key)
    
    def generate_cache_key(self, prefix: str, **kwargs) -> str:
        """Generate cache key from parameters"""
        key_parts = [prefix]
        for k, v in sorted(kwargs.items()):
            key_parts.append(f"{k}:{v}")
        
        key_str = ":".join(key_parts)
        # Hash if key is too long
        if len(key_str) > 200:
            key_str = f"{prefix}:{hashlib.md5(key_str.encode()).hexdigest()}"
        
        return key_str
    
    def clear_user_cache(self, user_id: str):
        """Clear all cache for a user"""
        patterns = [
            f"permissions:{user_id}",
            f"session:*{user_id}*",
            f"active_user:{user_id}",
            f"rate_limit:*{user_id}*"
        ]
        
        for pattern in patterns:
            if "*" in pattern:
                # Use Redis keys command for patterns
                keys = self.cache.redis_client.keys(f"{self.cache.prefix}:{pattern}")
                if keys:
                    self.cache.redis_client.delete(*keys)
            else:
                self.cache.delete(pattern)
    
    def get_cache_stats(self) -> Dict:
        """Get cache statistics"""
        if not self.cache.connected:
            return {"connected": False}
        
        try:
            info = self.cache.redis_client.info()
            return {
                "connected": True,
                "used_memory": info.get("used_memory_human", "N/A"),
                "connected_clients": info.get("connected_clients", 0),
                "total_commands_processed": info.get("total_commands_processed", 0),
                "keyspace_hits": info.get("keyspace_hits", 0),
                "keyspace_misses": info.get("keyspace_misses", 0),
                "hit_rate": (
                    info.get("keyspace_hits", 0) / 
                    (info.get("keyspace_hits", 0) + info.get("keyspace_misses", 1))
                ) * 100
            }
        except Exception as e:
            logger.error(f"❌ Error getting cache stats: {e}")
            return {"connected": True, "error": str(e)}

# Global cache manager instance
cache_manager = CamCheckCacheManager(os.environ.get('REDIS_URL', 'disabled'))
