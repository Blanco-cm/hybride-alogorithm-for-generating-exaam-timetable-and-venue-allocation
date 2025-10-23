require('dotenv').config();
const express = require('express');
const mysql = require('mysql2/promise');
const bodyParser = require('body-parser');
const cors = require('cors');

const app = express();
app.use(bodyParser.json());
app.use(cors());

// Database configuration
const dbConfig = {
  host: process.env.DB_HOST || 'localhost',
  user: process.env.DB_USER || 'root',
  password: process.env.DB_PASSWORD || '',
  database: process.env.DB_NAME || 'bigdata1',
  waitForConnections: true,
  connectionLimit: 10,
  queueLimit: 0
};

// Create MySQL connection pool
const pool = mysql.createPool(dbConfig);

// Test database connection
pool.getConnection()
  .then(conn => {
    console.log('Connected to MySQL database');
    conn.release();
  })
  .catch(err => {
    console.error('Error connecting to MySQL:', err);
    process.exit(1);
  });

// API endpoint to save timetable
app.post('/api/timetables', async (req, res) => {
  try {
    const { name, date, csv_data, timetable_json } = req.body;
    
    if (!name || !date || !csv_data || !timetable_json) {
      return res.status(400).json({ 
        success: false, 
        message: 'Missing required fields' 
      });
    }

    const connection = await pool.getConnection();
    
    try {
      const [result] = await connection.query(
        `INSERT INTO timetables 
        (name, date, csv_data, timetable_json, created_at) 
        VALUES (?, ?, ?, ?, NOW())`,
        [name, date, csv_data, timetable_json]
      );
      
      res.json({ 
        success: true, 
        message: 'Timetable saved successfully',
        id: result.insertId 
      });
    } finally {
      connection.release();
    }
  } catch (error) {
    console.error('Error saving timetable:', error);
    res.status(500).json({ 
      success: false, 
      message: 'Database error',
      error: error.message 
    });
  }
});

// API endpoint to get all timetables
app.get('/api/timetables', async (req, res) => {
  try {
    const connection = await pool.getConnection();
    
    try {
      const [rows] = await connection.query(
        'SELECT id, name, date, created_at FROM timetables ORDER BY created_at DESC'
      );
      
      res.json({ 
        success: true, 
        data: rows 
      });
    } finally {
      connection.release();
    }
  } catch (error) {
    console.error('Error fetching timetables:', error);
    res.status(500).json({ 
      success: false, 
      message: 'Database error' 
    });
  }
});

const PORT = process.env.PORT || 5013;
app.listen(PORT, () => {
  console.log(`Server running on port ${PORT}`);
});