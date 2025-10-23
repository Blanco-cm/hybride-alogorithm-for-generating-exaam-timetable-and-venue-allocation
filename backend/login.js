/*
const express = require('express');
const mysql = require('mysql2/promise'); // Using promise-based version
const bcrypt = require('bcryptjs');
const cors = require('cors');
const bodyParser = require('body-parser');
const jwt = require('jsonwebtoken');
const multer = require('multer');
const path = require('path');
const speakeasy = require('speakeasy'); // For 2FA
const nodemailer = require('nodemailer'); // For sending emails
const rateLimit = require('express-rate-limit'); // For rate limiting
const helmet = require('helmet'); // Security headers
const xss = require('xss-clean'); // XSS protection
const hpp = require('hpp'); // HTTP parameter pollution protection
const validator = require('validator'); // Input validation
require('dotenv').config();

const app = express();

// Enhanced security middleware
app.use(helmet());
app.use(xss());
app.use(hpp());
app.use(cors({
    origin: process.env.FRONTEND_URL || 'http://localhost:3000',
    credentials: true
}));
app.use(bodyParser.json({ limit: '10kb' }));
app.use('/uploads', express.static(path.join(__dirname, 'uploads')));

// Rate limiting
const limiter = rateLimit({
    windowMs: 15 * 60 * 1000, // 15 minutes
    max: 100, // limit each IP to 100 requests per windowMs
    message: 'Too many requests from this IP, please try again later'
});
app.use(limiter);

// MySQL connection pool
const pool = mysql.createPool({
    host: process.env.DB_HOST || 'localhost',
    user: process.env.DB_USER || 'root',
    password: process.env.DB_PASSWORD || '',
    database: process.env.DB_NAME || 'bigdata1',
    waitForConnections: true,
    connectionLimit: 10,
    queueLimit: 0
});

// Email transporter
const transporter = nodemailer.createTransport({
    service: 'gmail',
    auth: {
        user: process.env.EMAIL_USER,
        pass: process.env.EMAIL_PASS
    }
});

// JWT Secret
const JWT_SECRET = process.env.JWT_SECRET || 'your-secret-key';
const SESSION_SECRET = process.env.SESSION_SECRET || 'your-session-secret';

// Configure multer for file uploads
const storage = multer.diskStorage({
    destination: (req, file, cb) => {
        cb(null, 'uploads/');
    },
    filename: (req, file, cb) => {
        cb(null, `${Date.now()}-${file.originalname}`);
    }
});

const upload = multer({ 
    storage,
    fileFilter: (req, file, cb) => {
        if (file.mimetype.startsWith('image/')) {
            cb(null, true);
        } else {
            cb(new Error('Only image files are allowed!'), false);
        }
    },
    limits: {
        fileSize: 1024 * 1024 * 5 // 5MB limit
    }
});

// Login attempt tracking
const loginAttempts = new Map();
const LOCKOUT_TIME = 5 * 60 * 1000; // 5 minutes
const MAX_LOGIN_ATTEMPTS = 3;

// Middleware to check login attempts
const checkLoginAttempts = (req, res, next) => {
    const ip = req.ip;
    const attempts = loginAttempts.get(ip) || { count: 0, lastAttempt: 0 };
    
    if (attempts.count >= MAX_LOGIN_ATTEMPTS) {
        const timeSinceLastAttempt = Date.now() - attempts.lastAttempt;
        if (timeSinceLastAttempt < LOCKOUT_TIME) {
            return res.status(429).json({ 
                message: 'Too many login attempts. Please try again later.' 
            });
        } else {
            // Reset if lockout time has passed
            loginAttempts.delete(ip);
        }
    }
    
    next();
};

// Registration endpoint with enhanced validation
app.post('/register', async (req, res) => {
    try {
        const { username, email, phone_number, password, re_enter_password } = req.body;

        // Input validation
        if (!validator.isAlphanumeric(username)) {
            return res.status(400).json({ message: 'Username must be alphanumeric' });
        }
        
        if (!validator.isEmail(email)) {
            return res.status(400).json({ message: 'Invalid email format' });
        }
        
        if (!validator.isMobilePhone(phone_number)) {
            return res.status(400).json({ message: 'Invalid phone number' });
        }
        
        if (password !== re_enter_password) {
            return res.status(400).json({ message: 'Passwords do not match' });
        }
        
        // Enhanced password policy
        const passwordRegex = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[@$!%*?&])[A-Za-z\d@$!%*?&]{8,}$/;
        if (!passwordRegex.test(password)) {
            return res.status(400).json({ 
                message: 'Password must contain at least 8 characters, one uppercase, one lowercase, one number and one special character'
            });
        }

        // Check password strength
        if (password.length < 12) {
            return res.status(400).json({ 
                message: 'For better security, please use a password with at least 12 characters'
            });
        }

        // Check for common passwords
        const commonPasswords = ['password', '123456', 'qwerty', 'letmein'];
        if (commonPasswords.includes(password.toLowerCase())) {
            return res.status(400).json({ 
                message: 'Password is too common. Please choose a more unique password.'
            });
        }

        const hashedPassword = await bcrypt.hash(password, 12);
        const sql = 'INSERT INTO users (username, email, phone_number, password) VALUES (?, ?, ?, ?)';

        const [result] = await pool.execute(sql, [username, email, phone_number, hashedPassword]);
        
        // Generate 2FA secret for the user
        const secret = speakeasy.generateSecret({ length: 20 });
        await pool.execute(
            'UPDATE users SET two_factor_secret = ? WHERE id = ?',
            [secret.base32, result.insertId]
        );

        res.status(201).json({ message: 'User registered successfully' });
    } catch (error) {
        console.error('Registration error:', error);
        
        if (error.code === 'ER_DUP_ENTRY') {
            return res.status(409).json({ message: 'Username or email already exists' });
        }
        
        res.status(500).json({ message: 'Error registering user' });
    }
});

// Login endpoint with 2FA
app.post('/login', checkLoginAttempts, async (req, res) => {
    const { username, password } = req.body;
    const ip = req.ip;

    try {
        // Get user from database
        const [users] = await pool.execute(
            'SELECT * FROM users WHERE username = ?', 
            [username]
        );

        if (users.length === 0) {
            // Track failed attempt
            const attempts = loginAttempts.get(ip) || { count: 0, lastAttempt: 0 };
            loginAttempts.set(ip, { 
                count: attempts.count + 1, 
                lastAttempt: Date.now() 
            });
            
            return res.status(404).json({ message: 'User not found' });
        }

        const user = users[0];

        // Check if account is locked
        if (user.login_attempts >= MAX_LOGIN_ATTEMPTS && 
            new Date() - new Date(user.last_failed_login) < LOCKOUT_TIME) {
            return res.status(429).json({ 
                message: 'Account temporarily locked due to too many failed attempts. Please try again later.' 
            });
        }

        // Verify password
        const passwordIsValid = await bcrypt.compare(password, user.password);
        
        if (!passwordIsValid) {
            // Update failed login attempts
            await pool.execute(
                'UPDATE users SET login_attempts = login_attempts + 1, last_failed_login = NOW() WHERE id = ?',
                [user.id]
            );
            
            // Track failed attempt
            const attempts = loginAttempts.get(ip) || { count: 0, lastAttempt: 0 };
            loginAttempts.set(ip, { 
                count: attempts.count + 1, 
                lastAttempt: Date.now() 
            });
            
            return res.status(401).json({ message: 'Invalid credentials' });
        }

        // Check if 2FA is enabled
        if (user.two_factor_secret) {
            // Generate OTP
            const token = speakeasy.totp({
                secret: user.two_factor_secret,
                encoding: 'base32'
            });

            // Send OTP to user's email
            const mailOptions = {
                from: process.env.EMAIL_USER,
                to: user.email,
                subject: 'Your Two-Factor Authentication Code',
                text: `Your OTP code is: ${token}. This code will expire in 5 minutes.`
            };

            await transporter.sendMail(mailOptions);

            // Reset login attempts on successful password verification
            await pool.execute(
                'UPDATE users SET login_attempts = 0 WHERE id = ?',
                [user.id]
            );
            loginAttempts.delete(ip);

            return res.status(200).json({ 
                requires2FA: true,
                message: 'Two-factor authentication required. Check your email for the OTP.'
            });
        }

        // Generate JWT token
        const token = jwt.sign(
            { 
                id: user.id,
                username: user.username,
                ip: req.ip 
            }, 
            JWT_SECRET, 
            { expiresIn: '1h' }
        );

        // Update last login and reset attempts
        await pool.execute(
            'UPDATE users SET login_attempts = 0, last_login = NOW() WHERE id = ?',
            [user.id]
        );
        loginAttempts.delete(ip);

        res.status(200).json({ 
            message: 'Login successful', 
            token,
            userId: user.id,
            username: user.username
        });
    } catch (error) {
        console.error('Login error:', error);
        res.status(500).json({ message: 'Error logging in' });
    }
});

// OTP verification endpoint
app.post('/verify-otp', async (req, res) => {
    const { username, otp } = req.body;

    try {
        // Get user from database
        const [users] = await pool.execute(
            'SELECT * FROM users WHERE username = ?', 
            [username]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        const user = users[0];

        // Verify OTP
        const verified = speakeasy.totp.verify({
            secret: user.two_factor_secret,
            encoding: 'base32',
            token: otp,
            window: 1 // Allow 30 seconds before and after
        });

        if (!verified) {
            return res.status(401).json({ message: 'Invalid OTP' });
        }

        // Generate JWT token
        const token = jwt.sign(
            { 
                id: user.id,
                username: user.username,
                ip: req.ip 
            }, 
            JWT_SECRET, 
            { expiresIn: '1h' }
        );

        // Update last login
        await pool.execute(
            'UPDATE users SET last_login = NOW() WHERE id = ?',
            [user.id]
        );

        res.status(200).json({ 
            message: 'Two-factor authentication successful', 
            token,
            userId: user.id,
            username: user.username
        });
    } catch (error) {
        console.error('OTP verification error:', error);
        res.status(500).json({ message: 'Error verifying OTP' });
    }
});

// Profile endpoints with enhanced security
app.get('/profile/:userId', async (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    try {
        const decoded = jwt.verify(token, JWT_SECRET);
        
        if (decoded.id !== parseInt(req.params.userId)) {
            return res.status(403).json({ message: 'Forbidden' });
        }

        const [users] = await pool.execute(
            'SELECT username, email, phone_number AS phoneNumber, bio, profile_picture AS profilePicture FROM users WHERE id = ?',
            [req.params.userId]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        // Sanitize output
        const userData = {
            username: validator.escape(users[0].username),
            email: validator.escape(users[0].email),
            phoneNumber: validator.escape(users[0].phoneNumber),
            bio: validator.escape(users[0].bio),
            profilePicture: users[0].profilePicture
        };

        res.status(200).json(userData);
    } catch (error) {
        console.error('Profile fetch error:', error);
        res.status(401).json({ message: 'Unauthorized' });
    }
});

app.put('/profile', upload.single('profilePicture'), async (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    try {
        const decoded = jwt.verify(token, JWT_SECRET);
        const { username, email, phoneNumber, bio } = req.body;

        // Input validation
        if (!validator.isAlphanumeric(username)) {
            return res.status(400).json({ message: 'Username must be alphanumeric' });
        }
        
        if (!validator.isEmail(email)) {
            return res.status(400).json({ message: 'Invalid email format' });
        }
        
        if (!validator.isMobilePhone(phoneNumber)) {
            return res.status(400).json({ message: 'Invalid phone number' });
        }

        const profilePicture = req.file ? req.file.filename : null;

        let sql = 'UPDATE users SET username = ?, email = ?, phone_number = ?, bio = ?';
        let params = [
            validator.escape(username),
            validator.escape(email),
            validator.escape(phoneNumber),
            validator.escape(bio)
        ];

        if (profilePicture) {
            sql += ', profile_picture = ?';
            params.push(profilePicture);
        }

        sql += ' WHERE id = ?';
        params.push(decoded.id);

        await pool.execute(sql, params);
        
        res.status(200).json({ 
            message: 'Profile updated successfully',
            profilePicture: profilePicture || null
        });
    } catch (error) {
        console.error('Profile update error:', error);
        res.status(500).json({ message: 'Error updating profile' });
    }
});

// Security audit log
app.post('/security/log', async (req, res) => {
    const { userId, action, details, ipAddress } = req.body;
    
    try {
        await pool.execute(
            'INSERT INTO security_logs (user_id, action, details, ip_address) VALUES (?, ?, ?, ?)',
            [userId, action, details, ipAddress]
        );
        res.status(200).json({ message: 'Security log recorded' });
    } catch (error) {
        console.error('Security log error:', error);
        res.status(500).json({ message: 'Error recording security log' });
    }
});

// Error handling middleware
app.use((err, req, res, next) => {
    console.error(err.stack);
    res.status(500).json({ message: 'Something broke!' });
});

const PORT = process.env.PORT || 5020;
app.listen(PORT, () => {
    console.log(`Server running on port ${PORT}`);
    console.log('Security measures in place:');
    console.log('- Helmet for secure headers');
    console.log('- Rate limiting');
    console.log('- Input validation and sanitization');
    console.log('- Password hashing with bcrypt');
    console.log('- JWT authentication');
    console.log('- Two-factor authentication');
    console.log('- Account lockout after 3 failed attempts');
    console.log('- Security logging');
});
// Update the profile endpoint to get user ID from token
app.get('/profile', async (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    try {
        const decoded = jwt.verify(token, JWT_SECRET);
        
        const [users] = await pool.execute(
            'SELECT username, email, phone_number AS phoneNumber, bio, profile_picture AS profilePicture FROM users WHERE id = ?',
            [decoded.id]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        // Sanitize output
        const userData = {
            username: validator.escape(users[0].username),
            email: validator.escape(users[0].email),
            phoneNumber: validator.escape(users[0].phoneNumber),
            bio: validator.escape(users[0].bio),
            profilePicture: users[0].profilePicture
        };

        res.status(200).json(userData);
    } catch (error) {
        console.error('Profile fetch error:', error);
        res.status(401).json({ message: 'Unauthorized' });
    }
});*
const express = require('express');
const mysql = require('mysql2/promise');
const bcrypt = require('bcryptjs');
const cors = require('cors');
const bodyParser = require('body-parser');
const jwt = require('jsonwebtoken');
const multer = require('multer');
const path = require('path');
const speakeasy = require('speakeasy');
const nodemailer = require('nodemailer');
const rateLimit = require('express-rate-limit');
const helmet = require('helmet');
const xss = require('xss-clean');
const hpp = require('hpp');
const validator = require('validator');
require('dotenv').config();

const app = express();

// Enhanced security middleware
app.use(helmet());
app.use(xss());
app.use(hpp());
app.use(cors({
    origin: process.env.FRONTEND_URL || 'http://localhost:3000',
    credentials: true
}));
app.use(bodyParser.json({ limit: '10kb' }));
app.use('/uploads', express.static(path.join(__dirname, 'uploads')));

// Rate limiting
const limiter = rateLimit({
    windowMs: 15 * 60 * 1000,
    max: 100,
    message: 'Too many requests from this IP, please try again later'
});
app.use(limiter);

// MySQL connection pool
const pool = mysql.createPool({
    host: process.env.DB_HOST || 'localhost',
    user: process.env.DB_USER || 'root',
    password: process.env.DB_PASSWORD || '',
    database: process.env.DB_NAME || 'bigdata1',
    waitForConnections: true,
    connectionLimit: 10,
    queueLimit: 0
});

// Email transporter
const transporter = nodemailer.createTransport({
    service: 'gmail',
    auth: {
        user: process.env.EMAIL_USER,
        pass: process.env.EMAIL_PASS
    }
});

// JWT Secret
const JWT_SECRET = process.env.JWT_SECRET || 'your-secret-key';

// Configure multer for file uploads
const storage = multer.diskStorage({
    destination: (req, file, cb) => {
        cb(null, 'uploads/');
    },
    filename: (req, file, cb) => {
        cb(null, `${Date.now()}-${file.originalname}`);
    }
});

const upload = multer({ 
    storage,
    fileFilter: (req, file, cb) => {
        if (file.mimetype.startsWith('image/')) {
            cb(null, true);
        } else {
            cb(new Error('Only image files are allowed!'), false);
        }
    },
    limits: {
        fileSize: 1024 * 1024 * 5 // 5MB limit
    }
});

// Login attempt tracking
const loginAttempts = new Map();
const LOCKOUT_TIME = 5 * 60 * 1000;
const MAX_LOGIN_ATTEMPTS = 3;

// Registration endpoint
app.post('/register', async (req, res) => {
    try {
        const { username, email, phone_number, password, re_enter_password } = req.body;

        if (!validator.isAlphanumeric(username)) {
            return res.status(400).json({ message: 'Username must be alphanumeric' });
        }
        
        if (!validator.isEmail(email)) {
            return res.status(400).json({ message: 'Invalid email format' });
        }
        
        if (password !== re_enter_password) {
            return res.status(400).json({ message: 'Passwords do not match' });
        }
        
        const passwordRegex = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[@$!%*?&])[A-Za-z\d@$!%*?&]{8,}$/;
        if (!passwordRegex.test(password)) {
            return res.status(400).json({ 
                message: 'Password must contain at least 8 characters, one uppercase, one lowercase, one number and one special character'
            });
        }

        const hashedPassword = await bcrypt.hash(password, 12);
        const sql = 'INSERT INTO users (username, email, phone_number, password) VALUES (?, ?, ?, ?)';

        const [result] = await pool.execute(sql, [username, email, phone_number, hashedPassword]);
        
        const secret = speakeasy.generateSecret({ length: 20 });
        await pool.execute(
            'UPDATE users SET two_factor_secret = ? WHERE id = ?',
            [secret.base32, result.insertId]
        );

        res.status(201).json({ message: 'User registered successfully' });
    } catch (error) {
        console.error('Registration error:', error);
        
        if (error.code === 'ER_DUP_ENTRY') {
            return res.status(409).json({ message: 'Username or email already exists' });
        }
        
        res.status(500).json({ message: 'Error registering user' });
    }
});

// Login endpoint
app.post('/login', async (req, res) => {
    const { username, password } = req.body;
    const ip = req.ip;

    try {
        const [users] = await pool.execute(
            'SELECT * FROM users WHERE username = ?', 
            [username]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        const user = users[0];
        const passwordIsValid = await bcrypt.compare(password, user.password);
        
        if (!passwordIsValid) {
            return res.status(401).json({ message: 'Invalid credentials' });
        }

        // Generate JWT token
        const token = jwt.sign(
            { 
                id: user.id,
                username: user.username,
                ip: req.ip 
            }, 
            JWT_SECRET, 
            { expiresIn: '1h' }
        );

        // Get complete user data to return
        const [userData] = await pool.execute(
            'SELECT id, username, email, phone_number, bio, profile_picture FROM users WHERE id = ?',
            [user.id]
        );

        res.status(200).json({ 
            message: 'Login successful', 
            token,
            user: {
                id: userData[0].id,
                username: userData[0].username,
                email: userData[0].email,
                phoneNumber: userData[0].phone_number,
                bio: userData[0].bio,
                profilePicture: userData[0].profile_picture
            }
        });
    } catch (error) {
        console.error('Login error:', error);
        res.status(500).json({ message: 'Error logging in' });
    }
});
// Add this to your server.js after the login endpoint
app.get('/profile', async (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    try {
        const decoded = jwt.verify(token, JWT_SECRET);
        
        const [users] = await pool.execute(
            'SELECT username, email, phone_number AS phoneNumber, bio, profile_picture AS profilePicture FROM users WHERE id = ?',
            [decoded.id]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        res.status(200).json(users[0]);
    } catch (error) {
        console.error('Profile fetch error:', error);
        res.status(401).json({ message: 'Unauthorized' });
    }
});
// Profile endpoint - PUT
app.put('/profile', upload.single('profilePicture'), async (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    try {
        const decoded = jwt.verify(token, JWT_SECRET);
        const { username, email, phoneNumber, bio } = req.body;

        if (!validator.isAlphanumeric(username)) {
            return res.status(400).json({ message: 'Username must be alphanumeric' });
        }
        
        if (!validator.isEmail(email)) {
            return res.status(400).json({ message: 'Invalid email format' });
        }

        const profilePicture = req.file ? req.file.filename : null;

        let sql = 'UPDATE users SET username = ?, email = ?, phone_number = ?, bio = ?';
        let params = [
            validator.escape(username),
            validator.escape(email),
            validator.escape(phoneNumber),
            validator.escape(bio)
        ];

        if (profilePicture) {
            sql += ', profile_picture = ?';
            params.push(profilePicture);
        }

        sql += ' WHERE id = ?';
        params.push(decoded.id);

        await pool.execute(sql, params);
        
        // Get updated user data
        const [updatedUser] = await pool.execute(
            'SELECT username, email, phone_number AS phoneNumber, bio, profile_picture AS profilePicture FROM users WHERE id = ?',
            [decoded.id]
        );

        res.status(200).json({ 
            message: 'Profile updated successfully',
            user: {
                username: updatedUser[0].username,
                email: updatedUser[0].email,
                phoneNumber: updatedUser[0].phoneNumber,
                bio: updatedUser[0].bio,
                profilePicture: updatedUser[0].profilePicture
            }
        });
    } catch (error) {
        console.error('Profile update error:', error);
        res.status(500).json({ message: 'Error updating profile' });
    }
});

// Error handling middleware
app.use((err, req, res, next) => {
    console.error(err.stack);
    res.status(500).json({ message: 'Something broke!' });
});


router.post('/forgot-password', async (req, res) => {
    const { username } = req.body;

    try {
        // 1. Check if user exists
        const user = await db.query('SELECT * FROM users WHERE username = ?', [username]);
        
        if (!user || user.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        // 2. Generate reset token (6-digit code)
        const resetToken = crypto.randomInt(100000, 999999).toString();
        const expiresAt = new Date(Date.now() + 3600000); // 1 hour from now

        // 3. Store token in database
        await db.query(
            'INSERT INTO password_resets (user_id, token, expires_at) VALUES (?, ?, ?)',
            [user[0].id, resetToken, expiresAt]
        );

        // 4. Send email with reset token
        const mailOptions = {
            from: process.env.EMAIL_USER,
            to: user[0].email,
            subject: 'Password Reset Request',
            html: `
                <p>You requested a password reset for your account.</p>
                <p>Your reset code is: <strong>${resetToken}</strong></p>
                <p>This code will expire in 1 hour.</p>
                <p>If you didn't request this, please ignore this email.</p>
            `
        };

        await transporter.sendMail(mailOptions);

        res.json({ 
            message: 'Password reset code sent to your email',
            email: user[0].email // For demo purposes, don't do this in production
        });
    } catch (error) {
        console.error('Forgot password error:', error);
        res.status(500).json({ message: 'Error processing password reset' });
    }
});

const PORT = process.env.PORT || 5020;
app.listen(PORT, () => {
    console.log(`Server running on port ${PORT}`);
});*
const express = require('express');
const mysql = require('mysql2/promise');
const bcrypt = require('bcryptjs');
const cors = require('cors');
const bodyParser = require('body-parser');
const jwt = require('jsonwebtoken');
const multer = require('multer');
const path = require('path');
const speakeasy = require('speakeasy');
const nodemailer = require('nodemailer');
const rateLimit = require('express-rate-limit');
const helmet = require('helmet');
const xss = require('xss-clean');
const hpp = require('hpp');
const validator = require('validator');
const crypto = require('crypto');
require('dotenv').config();

const app = express();

// Enhanced security middleware
app.use(helmet());
app.use(xss());
app.use(hpp());
app.use(cors({
    origin: process.env.FRONTEND_URL || 'http://localhost:3000',
    credentials: true
}));
app.use(bodyParser.json({ limit: '10kb' }));
app.use('/uploads', express.static(path.join(__dirname, 'uploads')));

// Rate limiting
const limiter = rateLimit({
    windowMs: 15 * 60 * 1000,
    max: 100,
    message: 'Too many requests from this IP, please try again later'
});
app.use(limiter);

// MySQL connection pool
const pool = mysql.createPool({
    host: process.env.DB_HOST || 'localhost',
    user: process.env.DB_USER || 'root',
    password: process.env.DB_PASSWORD || '',
    database: process.env.DB_NAME || 'bigdata1',
    waitForConnections: true,
    connectionLimit: 10,
    queueLimit: 0
});

// Email transporter
const transporter = nodemailer.createTransport({
    service: 'gmail',
    auth: {
        user: process.env.EMAIL_USER,
        pass: process.env.EMAIL_PASS
    }
});

// JWT Secret
const JWT_SECRET = process.env.JWT_SECRET || 'your-secret-key';

// Configure multer for file uploads
const storage = multer.diskStorage({
    destination: (req, file, cb) => {
        cb(null, 'uploads/');
    },
    filename: (req, file, cb) => {
        cb(null, `${Date.now()}-${file.originalname}`);
    }
});

const upload = multer({ 
    storage,
    fileFilter: (req, file, cb) => {
        if (file.mimetype.startsWith('image/')) {
            cb(null, true);
        } else {
            cb(new Error('Only image files are allowed!'), false);
        }
    },
    limits: {
        fileSize: 1024 * 1024 * 5 // 5MB limit
    }
});

// Login attempt tracking
const loginAttempts = new Map();
const LOCKOUT_TIME = 5 * 60 * 1000;
const MAX_LOGIN_ATTEMPTS = 3;

// Utility function to check login attempts
const checkLoginAttempts = (ip) => {
    const attempt = loginAttempts.get(ip) || { count: 0, lastAttempt: 0 };
    
    if (attempt.count >= MAX_LOGIN_ATTEMPTS) {
        const timeSinceLastAttempt = Date.now() - attempt.lastAttempt;
        if (timeSinceLastAttempt < LOCKOUT_TIME) {
            return { locked: true, remaining: Math.ceil((LOCKOUT_TIME - timeSinceLastAttempt) / 1000) };
        } else {
            loginAttempts.delete(ip);
        }
    }
    return { locked: false };
};

// Registration endpoint
app.post('/register', async (req, res) => {
    try {
        const { username, email, phone_number, password, re_enter_password } = req.body;

        if (!validator.isAlphanumeric(username)) {
            return res.status(400).json({ message: 'Username must be alphanumeric' });
        }
        
        if (!validator.isEmail(email)) {
            return res.status(400).json({ message: 'Invalid email format' });
        }
        
        if (password !== re_enter_password) {
            return res.status(400).json({ message: 'Passwords do not match' });
        }
        
        const passwordRegex = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[@$!%*?&])[A-Za-z\d@$!%*?&]{8,}$/;
        if (!passwordRegex.test(password)) {
            return res.status(400).json({ 
                message: 'Password must contain at least 8 characters, one uppercase, one lowercase, one number and one special character'
            });
        }

        const hashedPassword = await bcrypt.hash(password, 12);
        const sql = 'INSERT INTO users (username, email, phone_number, password) VALUES (?, ?, ?, ?)';

        const [result] = await pool.execute(sql, [username, email, phone_number, hashedPassword]);
        
        const secret = speakeasy.generateSecret({ length: 20 });
        await pool.execute(
            'UPDATE users SET two_factor_secret = ? WHERE id = ?',
            [secret.base32, result.insertId]
        );

        res.status(201).json({ message: 'User registered successfully' });
    } catch (error) {
        console.error('Registration error:', error);
        
        if (error.code === 'ER_DUP_ENTRY') {
            return res.status(409).json({ message: 'Username or email already exists' });
        }
        
        res.status(500).json({ message: 'Error registering user' });
    }
});

// Login endpoint
app.post('/login', async (req, res) => {
    const { username, password } = req.body;
    const ip = req.ip;

    try {
        // Check if IP is locked
        const attemptCheck = checkLoginAttempts(ip);
        if (attemptCheck.locked) {
            return res.status(429).json({ 
                message: `Account temporarily locked. Please try again in ${attemptCheck.remaining} seconds.` 
            });
        }

        const [users] = await pool.execute(
            'SELECT * FROM users WHERE username = ?', 
            [username]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        const user = users[0];
        const passwordIsValid = await bcrypt.compare(password, user.password);
        
        if (!passwordIsValid) {
            // Increment login attempts
            const attempt = loginAttempts.get(ip) || { count: 0, lastAttempt: 0 };
            attempt.count += 1;
            attempt.lastAttempt = Date.now();
            loginAttempts.set(ip, attempt);
            
            return res.status(401).json({ 
                message: 'Invalid credentials',
                attemptsLeft: MAX_LOGIN_ATTEMPTS - attempt.count
            });
        }

        // Reset login attempts on successful login
        loginAttempts.delete(ip);

        // Generate JWT token
        const token = jwt.sign(
            { 
                id: user.id,
                username: user.username,
                ip: req.ip 
            }, 
            JWT_SECRET, 
            { expiresIn: '1h' }
        );

        // Get complete user data to return
        const [userData] = await pool.execute(
            'SELECT id, username, email, phone_number, bio, profile_picture FROM users WHERE id = ?',
            [user.id]
        );

        res.status(200).json({ 
            message: 'Login successful', 
            token,
            user: {
                id: userData[0].id,
                username: userData[0].username,
                email: userData[0].email,
                phoneNumber: userData[0].phone_number,
                bio: userData[0].bio,
                profilePicture: userData[0].profile_picture
            }
        });
    } catch (error) {
        console.error('Login error:', error);
        res.status(500).json({ message: 'Error logging in' });
    }
});

// Profile endpoint - GET
app.get('/profile', async (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    try {
        const decoded = jwt.verify(token, JWT_SECRET);
        
        const [users] = await pool.execute(
            'SELECT username, email, phone_number AS phoneNumber, bio, profile_picture AS profilePicture FROM users WHERE id = ?',
            [decoded.id]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        res.status(200).json(users[0]);
    } catch (error) {
        console.error('Profile fetch error:', error);
        res.status(401).json({ message: 'Unauthorized' });
    }
});

// Profile endpoint - PUT
app.put('/profile', upload.single('profilePicture'), async (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    try {
        const decoded = jwt.verify(token, JWT_SECRET);
        const { username, email, phoneNumber, bio } = req.body;

        if (!validator.isAlphanumeric(username)) {
            return res.status(400).json({ message: 'Username must be alphanumeric' });
        }
        
        if (!validator.isEmail(email)) {
            return res.status(400).json({ message: 'Invalid email format' });
        }

        const profilePicture = req.file ? req.file.filename : null;

        let sql = 'UPDATE users SET username = ?, email = ?, phone_number = ?, bio = ?';
        let params = [
            validator.escape(username),
            validator.escape(email),
            validator.escape(phoneNumber),
            validator.escape(bio)
        ];

        if (profilePicture) {
            sql += ', profile_picture = ?';
            params.push(profilePicture);
        }

        sql += ' WHERE id = ?';
        params.push(decoded.id);

        await pool.execute(sql, params);
        
        // Get updated user data
        const [updatedUser] = await pool.execute(
            'SELECT username, email, phone_number AS phoneNumber, bio, profile_picture AS profilePicture FROM users WHERE id = ?',
            [decoded.id]
        );

        res.status(200).json({ 
            message: 'Profile updated successfully',
            user: {
                username: updatedUser[0].username,
                email: updatedUser[0].email,
                phoneNumber: updatedUser[0].phoneNumber,
                bio: updatedUser[0].bio,
                profilePicture: updatedUser[0].profilePicture
            }
        });
    } catch (error) {
        console.error('Profile update error:', error);
        res.status(500).json({ message: 'Error updating profile' });
    }
});

// Forgot Password endpoint
app.post('/forgot-password', async (req, res) => {
    const { email } = req.body;

    try {
        // Check if user exists
        const [users] = await pool.execute('SELECT * FROM users WHERE email = ?', [email]);

        if (!users || users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        const user = users[0];

        // Generate reset token (6-digit code)
        const resetToken = crypto.randomInt(100000, 999999).toString();
        const expiresAt = new Date(Date.now() + 3600000); // 1 hour from now

        // Delete any existing tokens for this user
        await pool.execute('DELETE FROM password_resets WHERE user_id = ?', [user.id]);

        // Store new token in database
        await pool.execute(
            'INSERT INTO password_resets (user_id, token, expires_at) VALUES (?, ?, ?)',
            [user.id, resetToken, expiresAt]
        );

        // Send email with reset token
        const mailOptions = {
            from: process.env.EMAIL_USER,
            to: user.email,
            subject: 'Password Reset Request',
            html: `
                <p>You requested a password reset for your account.</p>
                <p>Your reset code is: <strong>${resetToken}</strong></p>
                <p>This code will expire in 1 hour.</p>
                <p>If you didn't request this, please ignore this email.</p>
            `
        };

        await transporter.sendMail(mailOptions);

        res.json({ 
            message: 'Password reset code sent to your registered email'
        });
    } catch (error) {
        console.error('Forgot password error:', error);
        res.status(500).json({ message: 'Error processing password reset' });
    }
});

// Reset Password endpoint
app.post('/reset-password', async (req, res) => {
    const { email, resetToken, newPassword } = req.body;

    // Validate input values
    if (!email || !resetToken || !newPassword) {
        return res.status(400).json({ message: 'All fields are required' });
    }

    try {
        // Verify the reset token
        const [results] = await pool.execute(`
            SELECT pr.*, u.email 
            FROM password_resets pr
            JOIN users u ON pr.user_id = u.id
            WHERE u.email = ? AND pr.token = ? AND pr.expires_at > NOW()
        `, [email, resetToken]);

        if (!results || results.length === 0) {
            return res.status(400).json({ message: 'Invalid or expired reset token' });
        }

        const resetRecord = results[0];

        // Validate new password
        const passwordRegex = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[@$!%*?&])[A-Za-z\d@$!%*?&]{8,}$/;
        if (!passwordRegex.test(newPassword)) {
            return res.status(400).json({ 
                message: 'Password must contain at least 8 characters, one uppercase, one lowercase, one number and one special character'
            });
        }

        // Hash the new password
        const hashedPassword = await bcrypt.hash(newPassword, 12);

        // Update user's password
        await pool.execute('UPDATE users SET password = ? WHERE id = ?', [
            hashedPassword, 
            resetRecord.user_id // Ensure this is defined
        ]);

        // Delete all reset tokens for this user
        await pool.execute('DELETE FROM password_resets WHERE user_id = ?', [resetRecord.user_id]);

        res.json({ message: 'Password reset successfully. You can now login with your new password.' });
    } catch (error) {
        console.error('Reset password error:', error);
        res.status(500).json({ message: 'Error resetting password' });
    }
});
// Verify OTP endpoint (for 2FA)
app.post('/verify-otp', async (req, res) => {
    const { username, otp } = req.body;

    try {
        // 1. Get user and their 2FA secret
        const [users] = await pool.execute(
            'SELECT id, username, two_factor_secret FROM users WHERE username = ?',
            [username]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        const user = users[0];

        // 2. Verify the OTP
        const verified = speakeasy.totp.verify({
            secret: user.two_factor_secret,
            encoding: 'base32',
            token: otp,
            window: 1
        });

        if (!verified) {
            return res.status(401).json({ message: 'Invalid OTP' });
        }

        // 3. Generate JWT token
        const token = jwt.sign(
            { 
                id: user.id,
                username: user.username,
                ip: req.ip 
            }, 
            JWT_SECRET, 
            { expiresIn: '1h' }
        );

        res.status(200).json({ 
            message: 'OTP verification successful',
            token,
            userId: user.id
        });
    } catch (error) {
        console.error('OTP verification error:', error);
        res.status(500).json({ message: 'Error verifying OTP' });
    }
});

// Error handling middleware
app.use((err, req, res, next) => {
    console.error(err.stack);
    
    if (err instanceof multer.MulterError) {
        return res.status(400).json({ message: 'File upload error: ' + err.message });
    } else if (err) {
        return res.status(500).json({ message: 'Something broke!' });
    }
    
    next();
});

const PORT = process.env.PORT || 5020;
app.listen(PORT, () => {
    console.log(`Server running on port ${PORT}`);
});*/
const express = require('express');
const mysql = require('mysql2/promise');
const bcrypt = require('bcryptjs');
const cors = require('cors');
const bodyParser = require('body-parser');
const jwt = require('jsonwebtoken');
const multer = require('multer');
const path = require('path');
const speakeasy = require('speakeasy');
const nodemailer = require('nodemailer');
const rateLimit = require('express-rate-limit');
const helmet = require('helmet');
const xss = require('xss-clean');
const hpp = require('hpp');
const validator = require('validator');
const crypto = require('crypto');
require('dotenv').config();

const app = express();

// Enhanced security middleware
app.use(helmet());
app.use(xss());
app.use(hpp());
app.use(cors({
    origin: process.env.FRONTEND_URL || 'http://localhost:3000',
    credentials: true
}));
app.use(bodyParser.json({ limit: '10kb' }));
app.use('/uploads', express.static(path.join(__dirname, 'uploads')));

// Rate limiting
const limiter = rateLimit({
    windowMs: 15 * 60 * 1000,
    max: 100,
    message: 'Too many requests from this IP, please try again later'
});
app.use(limiter);

// MySQL connection pool
const pool = mysql.createPool({
    host: process.env.DB_HOST || 'localhost',
    user: process.env.DB_USER || 'root',
    password: process.env.DB_PASSWORD || '',
    database: process.env.DB_NAME || 'bigdata1',
    waitForConnections: true,
    connectionLimit: 10,
    queueLimit: 0
});

// Email transporter
const transporter = nodemailer.createTransport({
    service: 'gmail',
    auth: {
        user: process.env.EMAIL_USER,
        pass: process.env.EMAIL_PASS
    }
});

// JWT Secret
const JWT_SECRET = process.env.JWT_SECRET || 'your-secret-key';

// Configure multer for file uploads
const storage = multer.diskStorage({
    destination: (req, file, cb) => {
        cb(null, 'uploads/');
    },
    filename: (req, file, cb) => {
        cb(null, `${Date.now()}-${file.originalname}`);
    }
});

const upload = multer({ 
    storage,
    fileFilter: (req, file, cb) => {
        if (file.mimetype.startsWith('image/')) {
            cb(null, true);
        } else {
            cb(new Error('Only image files are allowed!'), false);
        }
    },
    limits: {
        fileSize: 1024 * 1024 * 5 // 5MB limit
    }
});

// Login attempt tracking
const loginAttempts = new Map();
const LOCKOUT_TIME = 5 * 60 * 1000;
const MAX_LOGIN_ATTEMPTS = 3;

// Utility function to check login attempts
const checkLoginAttempts = (ip) => {
    const attempt = loginAttempts.get(ip) || { count: 0, lastAttempt: 0 };
    
    if (attempt.count >= MAX_LOGIN_ATTEMPTS) {
        const timeSinceLastAttempt = Date.now() - attempt.lastAttempt;
        if (timeSinceLastAttempt < LOCKOUT_TIME) {
            return { locked: true, remaining: Math.ceil((LOCKOUT_TIME - timeSinceLastAttempt) / 1000) };
        } else {
            loginAttempts.delete(ip);
        }
    }
    return { locked: false };
};

// Registration endpoint
app.post('/register', async (req, res) => {
    try {
        const { username, email, phone_number, password, re_enter_password } = req.body;

        if (!validator.isAlphanumeric(username)) {
            return res.status(400).json({ message: 'Username must be alphanumeric' });
        }
        
        if (!validator.isEmail(email)) {
            return res.status(400).json({ message: 'Invalid email format' });
        }
        
        if (password !== re_enter_password) {
            return res.status(400).json({ message: 'Passwords do not match' });
        }
        
        const passwordRegex = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[@$!%*?&])[A-Za-z\d@$!%*?&]{8,}$/;
        if (!passwordRegex.test(password)) {
            return res.status(400).json({ 
                message: 'Password must contain at least 8 characters, one uppercase, one lowercase, one number and one special character'
            });
        }

        const hashedPassword = await bcrypt.hash(password, 12);
        const sql = 'INSERT INTO users (username, email, phone_number, password) VALUES (?, ?, ?, ?)';

        const [result] = await pool.execute(sql, [username, email, phone_number, hashedPassword]);
        
        const secret = speakeasy.generateSecret({ length: 20 });
        await pool.execute(
            'UPDATE users SET two_factor_secret = ? WHERE id = ?',
            [secret.base32, result.insertId]
        );

        res.status(201).json({ message: 'User registered successfully' });
    } catch (error) {
        console.error('Registration error:', error);
        
        if (error.code === 'ER_DUP_ENTRY') {
            return res.status(409).json({ message: 'Username or email already exists' });
        }
        
        res.status(500).json({ message: 'Error registering user' });
    }
});

// Login endpoint
app.post('/login', async (req, res) => {
    const { username, password } = req.body;
    const ip = req.ip;

    try {
        const attemptCheck = checkLoginAttempts(ip);
        if (attemptCheck.locked) {
            return res.status(429).json({ 
                message: `Account temporarily locked. Please try again in ${attemptCheck.remaining} seconds.` 
            });
        }

        const [users] = await pool.execute(
            'SELECT * FROM users WHERE username = ?', 
            [username]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        const user = users[0];
        const passwordIsValid = await bcrypt.compare(password, user.password);
        
        if (!passwordIsValid) {
            const attempt = loginAttempts.get(ip) || { count: 0, lastAttempt: 0 };
            attempt.count += 1;
            attempt.lastAttempt = Date.now();
            loginAttempts.set(ip, attempt);
            
            return res.status(401).json({ 
                message: 'Invalid credentials',
                attemptsLeft: MAX_LOGIN_ATTEMPTS - attempt.count
            });
        }

        loginAttempts.delete(ip);

        const token = jwt.sign(
            { 
                id: user.id,
                username: user.username,
                ip: req.ip 
            }, 
            JWT_SECRET, 
            { expiresIn: '1h' }
        );

        const [userData] = await pool.execute(
            'SELECT id, username, email, phone_number, bio, profile_picture FROM users WHERE id = ?',
            [user.id]
        );

        res.status(200).json({ 
            message: 'Login successful', 
            token,
            user: {
                id: userData[0].id,
                username: userData[0].username,
                email: userData[0].email,
                phoneNumber: userData[0].phone_number,
                bio: userData[0].bio,
                profilePicture: userData[0].profile_picture
            }
        });
    } catch (error) {
        console.error('Login error:', error);
        res.status(500).json({ message: 'Error logging in' });
    }
});

// Forgot Password endpoint
app.post('/forgot-password', async (req, res) => {
    const { email } = req.body;

    try {
        const [users] = await pool.execute('SELECT * FROM users WHERE email = ?', [email]);

        if (!users || users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        const user = users[0];
        const resetToken = crypto.randomInt(100000, 999999).toString();
        const expiresAt = new Date(Date.now() + 3600000); // 1 hour from now

        await pool.execute('DELETE FROM password_resets WHERE user_id = ?', [user.id]);
        await pool.execute(
            'INSERT INTO password_resets (user_id, token, expires_at) VALUES (?, ?, ?)',
            [user.id, resetToken, expiresAt]
        );

        const mailOptions = {
            from: process.env.EMAIL_USER,
            to: user.email,
            subject: 'Password Reset Request',
            html: `
                <p>You requested a password reset for your account.</p>
                <p>Your reset code is: <strong>${resetToken}</strong></p>
                <p>This code will expire in 1 hour.</p>
                <p>If you didn't request this, please ignore this email.</p>
            `
        };

        await transporter.sendMail(mailOptions);

        res.json({ message: 'Password reset code sent to your registered email' });
    } catch (error) {
        console.error('Forgot password error:', error);
        res.status(500).json({ message: 'Error processing password reset' });
    }
});

// Reset Password endpoint
app.post('/reset-password', async (req, res) => {
    const { email, resetToken, newPassword } = req.body;

    if (!email || !resetToken || !newPassword) {
        return res.status(400).json({ message: 'All fields are required' });
    }

    try {
        const [results] = await pool.execute(`
            SELECT pr.*, u.email 
            FROM password_resets pr
            JOIN users u ON pr.user_id = u.id
            WHERE u.email = ? AND pr.token = ? AND pr.expires_at > NOW()
        `, [email, resetToken]);

        if (!results || results.length === 0) {
            return res.status(400).json({ message: 'Invalid or expired reset token' });
        }

        const resetRecord = results[0];

        const passwordRegex = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[@$!%*?&])[A-Za-z\d@$!%*?&]{8,}$/;
        if (!passwordRegex.test(newPassword)) {
            return res.status(400).json({ 
                message: 'Password must contain at least 8 characters, one uppercase, one lowercase, one number and one special character'
            });
        }

        const hashedPassword = await bcrypt.hash(newPassword, 12);

        await pool.execute('UPDATE users SET password = ? WHERE id = ?', [
            hashedPassword, 
            resetRecord.user_id
        ]);

        await pool.execute('DELETE FROM password_resets WHERE user_id = ?', [resetRecord.user_id]);

        res.json({ message: 'Password reset successfully. You can now login with your new password.' });
    } catch (error) {
        console.error('Reset password error:', error);
        res.status(500).json({ message: 'Error resetting password' });
    }
});

// Error handling middleware
app.use((err, req, res, next) => {
    console.error(err.stack);
    
    if (err instanceof multer.MulterError) {
        return res.status(400).json({ message: 'File upload error: ' + err.message });
    } else if (err) {
        return res.status(500).json({ message: 'Something broke!' });
    }
    
    next();
});

const PORT = process.env.PORT || 5020;
app.listen(PORT, () => {
    console.log(`Server running on port ${PORT}`);
});







// Profile endpoint - GET
app.get('/profile', async (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    try {
        const decoded = jwt.verify(token, JWT_SECRET);
        
        const [users] = await pool.execute(
            'SELECT username, email, phone_number AS phoneNumber, bio, profile_picture AS profilePicture FROM users WHERE id = ?',
            [decoded.id]
        );

        if (users.length === 0) {
            return res.status(404).json({ message: 'User not found' });
        }

        res.status(200).json(users[0]);
    } catch (error) {
        console.error('Profile fetch error:', error);
        res.status(401).json({ message: 'Unauthorized' });
    }
});

// Profile endpoint - PUT
app.put('/profile', upload.single('profilePicture'), async (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    try {
        const decoded = jwt.verify(token, JWT_SECRET);
        const { username, email, phoneNumber, bio } = req.body;

        if (!validator.isAlphanumeric(username)) {
            return res.status(400).json({ message: 'Username must be alphanumeric' });
        }
        
        if (!validator.isEmail(email)) {
            return res.status(400).json({ message: 'Invalid email format' });
        }

        const profilePicture = req.file ? req.file.filename : null;

        let sql = 'UPDATE users SET username = ?, email = ?, phone_number = ?, bio = ?';
        let params = [
            validator.escape(username),
            validator.escape(email),
            validator.escape(phoneNumber),
            validator.escape(bio)
        ];

        if (profilePicture) {
            sql += ', profile_picture = ?';
            params.push(profilePicture);
        }

        sql += ' WHERE id = ?';
        params.push(decoded.id);

        await pool.execute(sql, params);
        
        // Get updated user data
        const [updatedUser] = await pool.execute(
            'SELECT username, email, phone_number AS phoneNumber, bio, profile_picture AS profilePicture FROM users WHERE id = ?',
            [decoded.id]
        );

        res.status(200).json({ 
            message: 'Profile updated successfully',
            user: {
                username: updatedUser[0].username,
                email: updatedUser[0].email,
                phoneNumber: updatedUser[0].phoneNumber,
                bio: updatedUser[0].bio,
                profilePicture: updatedUser[0].profilePicture
            }
        });
    } catch (error) {
        console.error('Profile update error:', error);
        res.status(500).json({ message: 'Error updating profile' });
    }
});
