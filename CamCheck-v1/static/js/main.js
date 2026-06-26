// Main JavaScript file for CamCheck Web Application

// Global utility functions
function showMessage(message, type = 'info') {
    // Create toast notification
    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    toast.textContent = message;
    toast.style.cssText = `
        position: fixed;
        top: 20px;
        right: 20px;
        padding: 15px 20px;
        background: ${type === 'success' ? '#1faa00' : type === 'error' ? 'red' : '#333'};
        color: white;
        border-radius: 5px;
        z-index: 10000;
        animation: slideIn 0.3s ease-in-out;
    `;
    
    document.body.appendChild(toast);
    
    setTimeout(() => {
        toast.style.animation = 'slideOut 0.3s ease-in-out';
        setTimeout(() => toast.remove(), 300);
    }, 3000);
}

// Add animations
const style = document.createElement('style');
style.textContent = `
    @keyframes slideIn {
        from {
            transform: translateX(100%);
            opacity: 0;
        }
        to {
            transform: translateX(0);
            opacity: 1;
        }
    }
    
    @keyframes slideOut {
        from {
            transform: translateX(0);
            opacity: 1;
        }
        to {
            transform: translateX(100%);
            opacity: 0;
        }
    }
`;
document.head.appendChild(style);

// Handle form submissions
document.addEventListener('DOMContentLoaded', function() {
    const isLoginPage = window.location.pathname === '/login';
    const isAuditPage = window.location.pathname === '/audit-logs';
    if (!isLoginPage && !isAuditPage) {
        initRealtimeNotifications();
    }
});

// Network status monitoring
window.addEventListener('online', () => showMessage('Kết nối mạng đã khôi phục', 'success'));
window.addEventListener('offline', () => showMessage('Mất kết nối mạng', 'error'));


function renderGlobalNotification(text) {
    const host = document.getElementById('globalNotifications');
    if (!host) return;

    const item = document.createElement('div');
    item.className = 'global-notification-item';
    item.textContent = text;
    host.appendChild(item);

    setTimeout(() => {
        item.remove();
    }, 5000);
}


let notificationSource = null;

function initRealtimeNotifications() {
    if (!window.EventSource) return;
    
    if (notificationSource) {
        notificationSource.close();
    }

    notificationSource = new EventSource('/api/notifications/stream');
    notificationSource.addEventListener('checkin', (event) => {
        try {
            const data = JSON.parse(event.data);
            const payload = data.payload || {};
            const message = `Check-in mới: ${payload.employee_code || ''} - ${payload.name || ''} (${payload.section || ''})`;
            renderGlobalNotification(message);
        } catch (err) {
            // Ignore malformed events to keep stream alive.
        }
    });

    notificationSource.onerror = () => {
        // Browser EventSource auto-reconnects; no need to spam users.
    };
}

// Đảm bảo đóng kết nối EventSource khi rời trang để không bị quá giới hạn connection của trình duyệt
window.addEventListener('beforeunload', () => {
    if (notificationSource) {
        notificationSource.close();
    }
});
