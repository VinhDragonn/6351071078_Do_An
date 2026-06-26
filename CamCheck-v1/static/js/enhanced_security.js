// Enhanced Security Frontend Components
// JWT Authentication + 2FA + Advanced Features

class EnhancedSecurityManager {
    constructor() {
        this.token = localStorage.getItem('jwt_token') || null;
        this.user = JSON.parse(localStorage.getItem('user_info') || '{}');
        this.init();
    }

    init() {
        this.setupInterceptors();
        this.setupTokenRefresh();
        this.checkAuthStatus();
    }

    setupInterceptors() {
        // Add JWT token to all API requests
        const originalFetch = window.fetch;
        window.fetch = async (...args) => {
            const [url, options = {}] = args;
            
            if (this.token && url.includes('/api/')) {
                options.headers = {
                    ...options.headers,
                    'Authorization': `Bearer ${this.token}`,
                    'Content-Type': 'application/json'
                };
            }
            
            try {
                const response = await originalFetch(url, options);
                
                // Handle 401 Unauthorized
                if (response.status === 401) {
                    this.handleUnauthorized();
                }
                
                return response;
            } catch (error) {
                console.error('API Error:', error);
                throw error;
            }
        };
    }

    setupTokenRefresh() {
        // Refresh token before expiry
        if (this.token) {
            const payload = this.parseJWT(this.token);
            if (payload && payload.exp) {
                const expiryTime = payload.exp * 1000;
                const refreshTime = expiryTime - (5 * 60 * 1000); // 5 minutes before expiry
                
                const now = Date.now();
                if (now < refreshTime) {
                    setTimeout(() => this.refreshToken(), refreshTime - now);
                }
            }
        }
    }

    parseJWT(token) {
        try {
            const base64Url = token.split('.')[1];
            const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/');
            const jsonPayload = decodeURIComponent(atob(base64).split('').map(function(c) {
                return '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2);
            }).join(''));
            return JSON.parse(jsonPayload);
        } catch (error) {
            return null;
        }
    }

    async login(username, password, totpCode = null) {
        try {
            const response = await fetch('/api/enhanced_login', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    username,
                    password,
                    totp_code: totpCode
                })
            });

            const data = await response.json();

            if (data.success) {
                this.token = data.token;
                this.user = data.user;
                
                localStorage.setItem('jwt_token', this.token);
                localStorage.setItem('user_info', JSON.stringify(this.user));
                
                this.setupTokenRefresh();
                this.showNotification('Login successful!', 'success');
                
                // Redirect to dashboard
                window.location.href = '/';
                
                return { success: true };
            } else {
                this.showNotification(data.message || 'Login failed', 'error');
                return { success: false, message: data.message };
            }
        } catch (error) {
            this.showNotification('Login error: ' + error.message, 'error');
            return { success: false, message: error.message };
        }
    }

    async enable2FA() {
        try {
            const response = await fetch('/api/enable_2fa', {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${this.token}`,
                    'Content-Type': 'application/json'
                }
            });

            const data = await response.json();

            if (data.success) {
                return {
                    success: true,
                    secret: data.secret,
                    qrCode: data.qr_code
                };
            } else {
                this.showNotification(data.message || '2FA setup failed', 'error');
                return { success: false, message: data.message };
            }
        } catch (error) {
            this.showNotification('2FA setup error: ' + error.message, 'error');
            return { success: false, message: error.message };
        }
    }

    async verify2FASetup(totpCode) {
        try {
            const response = await fetch('/api/verify_2fa_setup', {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${this.token}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    totp_code: totpCode
                })
            });

            const data = await response.json();

            if (data.success) {
                this.showNotification('2FA enabled successfully!', 'success');
                return { success: true };
            } else {
                this.showNotification(data.message || '2FA verification failed', 'error');
                return { success: false, message: data.message };
            }
        } catch (error) {
            this.showNotification('2FA verification error: ' + error.message, 'error');
            return { success: false, message: error.message };
        }
    }

    logout() {
        // Clear local storage
        localStorage.removeItem('jwt_token');
        localStorage.removeItem('user_info');
        
        this.token = null;
        this.user = {};
        
        // Redirect to login
        window.location.href = '/login';
    }

    handleUnauthorized() {
        this.showNotification('Session expired. Please login again.', 'warning');
        this.logout();
    }

    checkAuthStatus() {
        if (!this.token) {
            if (window.location.pathname !== '/login') {
                window.location.href = '/login';
            }
            return;
        }

        // Check if token is expired
        const payload = this.parseJWT(this.token);
        if (payload && payload.exp) {
            const now = Date.now() / 1000;
            if (now > payload.exp) {
                this.handleUnauthorized();
                return;
            }
        }

        // Update UI with user info
        this.updateUI();
    }

    updateUI() {
        // Update user info display
        const userDisplay = document.getElementById('userInfo');
        if (userDisplay) {
            userDisplay.textContent = `${this.user.username} (${this.user.role})`;
        }

        // Show/hide role-based elements
        const adminElements = document.querySelectorAll('.admin-only');
        const supervisorElements = document.querySelectorAll('.supervisor-only');
        
        adminElements.forEach(el => {
            el.style.display = this.user.role === 'admin' ? 'block' : 'none';
        });
        
        supervisorElements.forEach(el => {
            el.style.display = ['admin', 'supervisor'].includes(this.user.role) ? 'block' : 'none';
        });
    }

    showNotification(message, type = 'info') {
        // Create notification element
        const notification = document.createElement('div');
        notification.className = `notification notification-${type}`;
        notification.textContent = message;
        
        // Add styles
        Object.assign(notification.style, {
            position: 'fixed',
            top: '20px',
            right: '20px',
            padding: '15px 20px',
            backgroundColor: type === 'success' ? '#28a745' : 
                           type === 'error' ? '#dc3545' : 
                           type === 'warning' ? '#ffc107' : '#17a2b8',
            color: 'white',
            borderRadius: '5px',
            zIndex: '10000',
            opacity: '0',
            transform: 'translateX(100%)',
            transition: 'all 0.3s ease'
        });
        
        document.body.appendChild(notification);
        
        // Animate in
        setTimeout(() => {
            notification.style.opacity = '1';
            notification.style.transform = 'translateX(0)';
        }, 100);
        
        // Remove after 3 seconds
        setTimeout(() => {
            notification.style.opacity = '0';
            notification.style.transform = 'translateX(100%)';
            setTimeout(() => {
                if (notification.parentNode) {
                    notification.parentNode.removeChild(notification);
                }
            }, 300);
        }, 3000);
    }

    async refreshToken() {
        try {
            // This would be implemented with a refresh token endpoint
            console.log('Token refresh needed');
        } catch (error) {
            console.error('Token refresh failed:', error);
        }
    }

    hasPermission(permission) {
        return this.user.permissions && this.user.permissions.includes(permission);
    }

    hasRole(role) {
        return this.user.role === role;
    }
}

// 2FA Setup Modal
class TwoFactorSetup {
    constructor() {
        this.modal = null;
        this.secret = '';
        this.qrCode = '';
    }

    async show() {
        const securityManager = window.securityManager;
        const result = await securityManager.enable2FA();
        
        if (result.success) {
            this.secret = result.secret;
            this.qrCode = result.qrCode;
            this.createModal();
        }
    }

    createModal() {
        // Create modal HTML
        const modalHTML = `
            <div id="twoFactorModal" class="modal">
                <div class="modal-content">
                    <div class="modal-header">
                        <h3>Enable Two-Factor Authentication</h3>
                        <button class="close-btn" onclick="this.closest('.modal').remove()">&times;</button>
                    </div>
                    <div class="modal-body">
                        <div class="qr-code-container">
                            <img src="${this.qrCode}" alt="QR Code" />
                            <p>Scan this QR code with your authenticator app</p>
                        </div>
                        <div class="manual-entry">
                            <p>Or enter this code manually:</p>
                            <code>${this.secret}</code>
                        </div>
                        <div class="verification">
                            <input type="text" id="totpCode" placeholder="Enter 6-digit code" maxlength="6" />
                            <button onclick="window.twoFactorSetup.verify()">Verify</button>
                        </div>
                    </div>
                </div>
            </div>
        `;

        // Add modal styles
        const modalStyles = `
            <style>
                .modal {
                    position: fixed;
                    top: 0;
                    left: 0;
                    width: 100%;
                    height: 100%;
                    background: rgba(0,0,0,0.5);
                    display: flex;
                    justify-content: center;
                    align-items: center;
                    z-index: 10000;
                }
                .modal-content {
                    background: white;
                    padding: 20px;
                    border-radius: 10px;
                    max-width: 500px;
                    width: 90%;
                }
                .modal-header {
                    display: flex;
                    justify-content: space-between;
                    align-items: center;
                    margin-bottom: 20px;
                }
                .qr-code-container {
                    text-align: center;
                    margin-bottom: 20px;
                }
                .qr-code-container img {
                    max-width: 200px;
                    height: auto;
                }
                .manual-entry {
                    background: #f8f9fa;
                    padding: 15px;
                    border-radius: 5px;
                    margin-bottom: 20px;
                }
                .manual-entry code {
                    background: #e9ecef;
                    padding: 5px 10px;
                    border-radius: 3px;
                    font-family: monospace;
                }
                .verification {
                    display: flex;
                    gap: 10px;
                }
                .verification input {
                    flex: 1;
                    padding: 10px;
                    border: 1px solid #ddd;
                    border-radius: 5px;
                    font-size: 18px;
                    text-align: center;
                    letter-spacing: 2px;
                }
                .verification button {
                    padding: 10px 20px;
                    background: #007bff;
                    color: white;
                    border: none;
                    border-radius: 5px;
                    cursor: pointer;
                }
                .close-btn {
                    background: none;
                    border: none;
                    font-size: 24px;
                    cursor: pointer;
                }
            </style>
        `;

        document.head.insertAdjacentHTML('beforeend', modalStyles);
        document.body.insertAdjacentHTML('beforeend', modalHTML);
    }

    async verify() {
        const totpCode = document.getElementById('totpCode').value;
        
        if (!totpCode || totpCode.length !== 6) {
            window.securityManager.showNotification('Please enter a valid 6-digit code', 'error');
            return;
        }

        const securityManager = window.securityManager;
        const result = await securityManager.verify2FASetup(totpCode);
        
        if (result.success) {
            // Close modal
            const modal = document.getElementById('twoFactorModal');
            if (modal) {
                modal.remove();
            }
        }
    }
}

// Enhanced Login Form
class EnhancedLoginForm {
    constructor() {
        this.setupLoginForm();
    }

    setupLoginForm() {
        const loginForm = document.getElementById('loginForm');
        if (loginForm) {
            loginForm.addEventListener('submit', (e) => {
                e.preventDefault();
                this.handleLogin();
            });
        }

        // Add 2FA input if needed
        const totpContainer = document.getElementById('totpContainer');
        if (totpContainer) {
            totpContainer.style.display = 'none';
        }
    }

    async handleLogin() {
        const username = document.getElementById('username').value;
        const password = document.getElementById('password').value;
        const totpCode = document.getElementById('totpCode')?.value;

        const securityManager = window.securityManager;
        const result = await securityManager.login(username, password, totpCode);

        if (result.success) {
            // Login handled by security manager
        } else if (result.requires_2fa) {
            // Show 2FA input
            const totpContainer = document.getElementById('totpContainer');
            if (totpContainer) {
                totpContainer.style.display = 'block';
                document.getElementById('totpCode').focus();
            }
        }
    }
}

// Initialize components
document.addEventListener('DOMContentLoaded', function() {
    window.securityManager = new EnhancedSecurityManager();
    window.twoFactorSetup = new TwoFactorSetup();
    window.enhancedLoginForm = new EnhancedLoginForm();
    
    // Add 2FA setup button if user is admin
    const setup2FABtn = document.getElementById('setup2FABtn');
    if (setup2FABtn && window.securityManager.hasRole('admin')) {
        setup2FABtn.addEventListener('click', () => {
            window.twoFactorSetup.show();
        });
    }
});
