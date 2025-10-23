require('dotenv').config();
const express = require('express');
const mysql = require('mysql2/promise');
const cors = require('cors');
const path = require('path');
const fs = require('fs');

const app = express();
app.use(cors());
app.use(express.json());

// Use the same DB config as your main server
const dbConfig = {
  host: process.env.DB_HOST || 'localhost',
  user: process.env.DB_USER || 'root',
  password: process.env.DB_PASSWORD || '',
  database: process.env.DB_NAME || 'bigdata1',
  waitForConnections: true,
  connectionLimit: 10,
  queueLimit: 0
};

const pool = mysql.createPool(dbConfig);

// API endpoint to search timetables
app.get('/api/timetables/search', async (req, res) => {
  try {
    const { query } = req.query;
    const connection = await pool.getConnection();
    
    try {
      const [rows] = await connection.query(
        `SELECT id, name, date, csv_filename, created_at 
         FROM timetables 
         WHERE name LIKE ? OR csv_filename LIKE ?
         ORDER BY created_at DESC`,
        [`%${query}%`, `%${query}%`]
      );
      
      res.json({
        success: true,
        data: rows.map(row => ({
          ...row,
          formatted_date: new Date(row.created_at).toLocaleString()
        }))
      });
    } finally {
      connection.release();
    }
  } catch (error) {
    console.error('Search error:', error);
    res.status(500).json({ 
      success: false, 
      error: 'Failed to search timetables' 
    });
  }
});

// API endpoint to get timetable data
app.get('/api/timetables/:filename', async (req, res) => {
  try {
    const { filename } = req.params;
    const connection = await pool.getConnection();
    
    try {
      const [rows] = await connection.query(
        `SELECT csv_data FROM timetables WHERE csv_filename = ?`,
        [filename]
      );
      
      if (rows.length === 0) {
        return res.status(404).json({ 
          success: false, 
          error: 'Timetable not found' 
        });
      }
      
      res.json({
        success: true,
        data: rows[0].csv_data
      });
    } finally {
      connection.release();
    }
  } catch (error) {
    console.error('Fetch error:', error);
    res.status(500).json({ 
      success: false, 
      error: 'Failed to fetch timetable' 
    });
  }
});

const PORT = process.env.VIEWER_PORT || 5008;
app.listen(PORT, () => {
  console.log(`Timetable viewer server running on port ${PORT}`);
});