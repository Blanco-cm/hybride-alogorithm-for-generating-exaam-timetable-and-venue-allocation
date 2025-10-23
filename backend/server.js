
require('dotenv').config();
const express = require('express');
const mysql = require('mysql2/promise');
const bodyParser = require('body-parser');
const cors = require('cors');
const path = require('path');
const fs = require('fs');
const { v4: uuidv4 } = require('uuid');
const sanitizeFilename = require('sanitize-filename');

const app = express();
app.use(bodyParser.json({ limit: '50mb' }));
app.use(cors());

// Enhanced DB configuration
const dbConfig = {
  host: process.env.DB_HOST || 'localhost',
  user: process.env.DB_USER || 'root',
  password: process.env.DB_PASSWORD || '',
  database: process.env.DB_NAME || 'bigdata1',
  waitForConnections: true,
  connectionLimit: 10,
  queueLimit: 0,
  timezone: 'UTC'
};

const pool = mysql.createPool(dbConfig);

// Initialize database table with proper auto-increment
async function initializeDatabase() {
  const connection = await pool.getConnection();
  try {
    await connection.query(`
      CREATE TABLE IF NOT EXISTS timetables (
        id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        date DATE NOT NULL,
        csv_data LONGTEXT NOT NULL,
        timetable_json LONGTEXT NOT NULL,
        csv_filename VARCHAR(255) NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
      ) AUTO_INCREMENT=1;
    `);
    console.log('Database table initialized/verified');
  } catch (error) {
    console.error('Database initialization error:', error);
  } finally {
    connection.release();
  }
}

// Call initialization on startup
initializeDatabase();

// Health check endpoint
app.get('/api/health', (req, res) => {
  res.json({ status: 'healthy', timestamp: new Date() });
});

// Create secure backups directory
const backupsDir = path.join(__dirname, 'backups');
if (!fs.existsSync(backupsDir)) {
  fs.mkdirSync(backupsDir, { recursive: true });
}

// Middleware for standardized responses
app.use((req, res, next) => {
  res.apiSuccess = (data, message = '') => {
    res.json({ success: true, data, message });
  };
  res.apiError = (message, status = 400) => {
    res.status(status).json({ success: false, error: message });
  };
  next();
});

// Enhanced timetable saving with auto-increment protection
app.post('/api/timetables', async (req, res) => {
  try {
    const { name, date, csv_data, timetable_json } = req.body;
    
    // Validate inputs
    if (!name || !date || !csv_data || !timetable_json) {
      return res.apiError('Missing required fields');
    }

    // Validate JSON structure
    try {
      JSON.parse(timetable_json);
    } catch (e) {
      return res.apiError('Invalid timetable JSON');
    }

    // Generate secure filename
    const safeName = sanitizeFilename(name);
    const csvFileName = `${safeName}_${uuidv4()}.csv`;
    const csvFilePath = path.join(backupsDir, csvFileName);

    // Write file securely
    fs.writeFileSync(csvFilePath, csv_data, 'utf8');

    const connection = await pool.getConnection();
    
    try {
      // First reset auto-increment if needed
      await connection.query(`
        ALTER TABLE timetables AUTO_INCREMENT = 1
      `);

      // Then insert without specifying ID
      const [result] = await connection.query(
        `INSERT INTO timetables 
        (name, date, csv_data, timetable_json, csv_filename) 
        VALUES (?, ?, ?, ?, ?)`,
        [name, date, csv_data, timetable_json, csvFileName]
      );
      
      res.apiSuccess({
        id: result.insertId,
        filename: csvFileName
      }, 'Timetable saved successfully');
    } catch (error) {
      if (error.code === 'ER_DUP_ENTRY') {
        // If duplicate key error occurs, retry with new auto-increment
        const [result] = await connection.query(
          `INSERT INTO timetables 
          (name, date, csv_data, timetable_json, csv_filename) 
          VALUES (?, ?, ?, ?, ?)`,
          [name, date, csv_data, timetable_json, csvFileName]
        );
        return res.apiSuccess({
          id: result.insertId,
          filename: csvFileName
        }, 'Timetable saved successfully after retry');
      }
      throw error;
    } finally {
      connection.release();
    }
  } catch (error) {
    console.error('Error saving timetable:', error);
    res.apiError('Failed to save timetable', 500);
  }
});

// In your backend (Node.js/Express)
app.get('/api/chairpersons', async (req, res) => {
  try {
    const result = await pool.query('SELECT * FROM chairpersons');
    res.json({ success: true, data: result.rows });
  } catch (error) {
    res.status(500).json({ success: false, message: error.message });
  }
});
// ... [rest of your existing endpoints remain unchanged] ...

const PORT = process.env.PORT || 5007;
app.listen(PORT, () => {
  console.log(`Server running on port ${PORT}`);
});