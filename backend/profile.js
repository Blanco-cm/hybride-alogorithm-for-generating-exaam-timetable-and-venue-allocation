const express = require('express');
const mysql = require('mysql2');
const jwt = require('jsonwebtoken');
const cors = require('cors');

const app = express();
app.use(cors());
app.use(express.json());

// MySQL connection setup
const db = mysql.createConnection({
    host: 'localhost',
    user: 'root',
    password: '',
    database: 'bigdata1'
});

db.connect((err) => {
    if (err) throw err;
    console.log('MySQL connected...');
});

// Profile endpoint
app.get('/profile', (req, res) => {
    const token = req.headers['authorization']?.split(' ')[1];
    if (!token) {
        return res.status(401).json({ message: 'No token provided' });
    }

    jwt.verify(token, process.env.JWT_SECRET, (err, decoded) => {
        if (err) {
            return res.status(401).json({ message: 'Unauthorized' });
        }

        const sql = 'SELECT username, email, phone_number AS phoneNumber, bio, profile_picture AS profilePicture FROM users WHERE id = ?';
        db.query(sql, [decoded.id], (err, result) => {
            if (err) {
                console.error(err);
                return res.status(500).json({ message: 'Error fetching profile' });
            }
            res.status(200).json(result[0]);
        });
    });
});

// Start server
const PORT = 5020;
app.listen(PORT, () => {
    console.log(`Server running on port ${PORT}`);
});