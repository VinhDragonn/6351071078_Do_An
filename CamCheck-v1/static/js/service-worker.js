// CamCheck Pro Service Worker for PWA functionality
const CACHE_NAME = 'camcheck-pro-v2.0';
const urlsToCache = [
  '/',
  '/static/css/style.css',
  '/static/js/main.js',
  '/static/js/enhanced_security.js',
  '/static/icons/icon-192x192.png',
  '/static/icons/icon-512x512.png',
  '/templates/enhanced_login.html'
];

// Install event - cache resources
self.addEventListener('install', event => {
  console.log('🔧 Service Worker: Installing...');
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => {
        console.log('📦 Service Worker: Caching app shell');
        return cache.addAll(urlsToCache);
      })
      .then(() => self.skipWaiting())
  );
});

// Activate event - clean up old caches
self.addEventListener('activate', event => {
  console.log('🚀 Service Worker: Activating...');
  event.waitUntil(
    caches.keys().then(cacheNames => {
      return Promise.all(
        cacheNames.map(cacheName => {
          if (cacheName !== CACHE_NAME) {
            console.log('🗑️ Service Worker: Deleting old cache:', cacheName);
            return caches.delete(cacheName);
          }
        })
      );
    }).then(() => self.clients.claim())
  );
});

// Fetch event - serve from cache when offline
self.addEventListener('fetch', event => {
  const request = event.request;
  
  // Skip non-GET requests
  if (request.method !== 'GET') {
    return;
  }
  
  // Skip cross-origin requests
  if (!request.url.startsWith(self.location.origin)) {
    return;
  }
  
  event.respondWith(
    caches.match(request)
      .then(response => {
        // Cache hit - return response
        if (response) {
          console.log('📋 Service Worker: Serving from cache:', request.url);
          return response;
        }
        
        // Network request
        console.log('🌐 Service Worker: Fetching from network:', request.url);
        return fetch(request).then(response => {
          // Check if valid response
          if (!response || response.status !== 200 || response.type !== 'basic') {
            return response;
          }
          
          // Clone response for caching
          const responseToCache = response.clone();
          
          // Cache successful responses
          if (shouldCache(request)) {
            caches.open(CACHE_NAME)
              .then(cache => {
                cache.put(request, responseToCache);
              });
          }
          
          return response;
        }).catch(() => {
          // Offline fallback
          console.log('⚠️ Service Worker: Network failed, serving offline page');
          return caches.match('/offline.html');
        });
      })
  );
});

// Background sync for offline check-ins
self.addEventListener('sync', event => {
  if (event.tag === 'background-sync-checkins') {
    console.log('🔄 Service Worker: Background sync for check-ins');
    event.waitUntil(syncOfflineCheckins());
  }
});

// Push notifications
self.addEventListener('push', event => {
  console.log('📱 Service Worker: Push message received');
  
  const options = {
    body: event.data ? event.data.text() : 'New notification from CamCheck',
    icon: '/static/icons/icon-192x192.png',
    badge: '/static/icons/badge-72x72.png',
    vibrate: [100, 50, 100],
    data: {
      dateOfArrival: Date.now(),
      primaryKey: 1
    },
    actions: [
      {
        action: 'explore',
        title: 'View Details',
        icon: '/static/icons/checkin-96x96.png'
      },
      {
        action: 'close',
        title: 'Close',
        icon: '/static/icons/close-96x96.png'
      }
    ]
  };
  
  event.waitUntil(
    self.registration.showNotification('CamCheck Pro', options)
  );
});

// Handle notification clicks
self.addEventListener('notificationclick', event => {
  console.log('👆 Service Worker: Notification click received');
  
  event.notification.close();
  
  if (event.action === 'explore') {
    event.waitUntil(
      clients.openWindow('/kpi')
    );
  } else if (event.action === 'close') {
    // Just close the notification
  } else {
    // Default action - open app
    event.waitUntil(
      clients.openWindow('/')
    );
  }
});

// Helper functions
function shouldCache(request) {
  // Cache static assets and API responses that don't change frequently
  const cacheableTypes = [
    'text/css',
    'application/javascript',
    'image/png',
    'image/jpeg',
    'image/svg+xml'
  ];
  
  const contentType = request.headers.get('content-type');
  return cacheableTypes.some(type => contentType && contentType.includes(type));
}

async function syncOfflineCheckins() {
  // Get offline check-ins from IndexedDB
  const offlineCheckins = await getOfflineCheckins();
  
  for (const checkin of offlineCheckins) {
    try {
      // Send to server
      const response = await fetch('/api/process_frame', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${checkin.token}`
        },
        body: JSON.stringify(checkin.data)
      });
      
      if (response.ok) {
        // Remove from offline storage
        await removeOfflineCheckin(checkin.id);
        console.log('✅ Service Worker: Synced check-in:', checkin.id);
      }
    } catch (error) {
      console.error('❌ Service Worker: Failed to sync check-in:', error);
    }
  }
}

// IndexedDB helpers for offline storage
async function getOfflineCheckins() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('CamCheckOffline', 1);
    
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const transaction = db.transaction(['checkins'], 'readonly');
      const store = transaction.objectStore('checkins');
      const getAllRequest = store.getAll();
      
      getAllRequest.onsuccess = () => resolve(getAllRequest.result);
      getAllRequest.onerror = () => reject(getAllRequest.error);
    };
    
    request.onupgradeneeded = (event) => {
      const db = event.target.result;
      if (!db.objectStoreNames.contains('checkins')) {
        db.createObjectStore('checkins', { keyPath: 'id' });
      }
    };
  });
}

async function removeOfflineCheckin(id) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('CamCheckOffline', 1);
    
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const transaction = db.transaction(['checkins'], 'readwrite');
      const store = transaction.objectStore('checkins');
      const deleteRequest = store.delete(id);
      
      deleteRequest.onsuccess = () => resolve();
      deleteRequest.onerror = () => reject(deleteRequest.error);
    };
  });
}

// Message handling for client communication
self.addEventListener('message', event => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

console.log('🚀 CamCheck Pro Service Worker loaded successfully!');
