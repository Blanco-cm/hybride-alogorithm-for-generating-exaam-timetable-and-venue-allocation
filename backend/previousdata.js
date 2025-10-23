// server.js
const express = require('express');
const mysql = require('mysql2/promise'); // Using promise-based API
const cors = require('cors');
const bodyParser = require('body-parser');

const app = express();
app.use(cors());
app.use(bodyParser.json());

// Database configuration for bigdata1
const dbConfig = {
  host: 'localhost',
  user: 'root', // Replace with your MySQL username
  password: '', // Replace with your MySQL password
  database: 'bigdata1',
  waitForConnections: true,
  connectionLimit: 10,
  queueLimit: 0
};

// Create a connection pool
const pool = mysql.createPool(dbConfig);

// Create timetables table if not exists
async function initializeDatabase() {
  let connection;
  try {
    connection = await pool.getConnection();
    await connection.query(`
      CREATE TABLE IF NOT EXISTS timetables (
        id INT AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        csv_data TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_name (name)
      ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    `);
    console.log('Database initialized');
  } catch (error) {
    console.error('Database initialization failed:', error);
  } finally {
    if (connection) connection.release();
  }
}

initializeDatabase();

// Helper function to convert data to CSV
function jsonToCsv(data) {
  if (!data || data.length === 0) return '';
  
  const headers = Object.keys(data[0]);
  let csv = headers.join(',') + '\n';
  
  data.forEach(row => {
    const values = headers.map(header => {
      let value = row[header] || '';
      // Escape quotes and wrap in quotes if contains commas
      if (typeof value === 'string' && (value.includes(',') || value.includes('"'))) {
        value = `"${value.replace(/"/g, '""')}"`;
      }
      return value;
    });
    csv += values.join(',') + '\n';
  });
  
  return csv;
}

// Helper function to parse CSV to JSON
function csvToJson(csv) {
  const lines = csv.split('\n').filter(line => line.trim() !== '');
  if (lines.length < 2) return [];
  
  const headers = lines[0].split(',').map(h => h.trim());
  const result = [];
  
  for (let i = 1; i < lines.length; i++) {
    const values = lines[i].split(/,(?=(?:(?:[^"]*"){2})*[^"]*$)/);
    const row = {};
    
    headers.forEach((header, index) => {
      let value = values[index] || '';
      // Remove surrounding quotes if present
      if (value.startsWith('"') && value.endsWith('"')) {
        value = value.substring(1, value.length - 1).replace(/""/g, '"');
      }
      row[header] = value;
    });
    
    result.push(row);
  }
  
  return result;
}

// Save timetable to database
app.post('/api/timetables', async (req, res) => {
  const { name, data } = req.body;
  
  if (!name || !data) {
    return res.status(400).json({ error: 'Name and data are required' });
  }
  
  try {
    const csv = jsonToCsv(data);
    const [result] = await pool.query(
      'INSERT INTO timetables (name, csv_data) VALUES (?, ?)',
      [name, csv]
    );
    
    res.status(201).json({ 
      id: result.insertId,
      name,
      createdAt: new Date().toISOString()
    });
  } catch (error) {
    console.error('Error saving timetable:', error);
    res.status(500).json({ error: 'Failed to save timetable' });
  }
});

// Search timetables by name
app.get('/api/timetables/search', async (req, res) => {
  const { query } = req.query;
  
  try {
    let sql = 'SELECT id, name, created_at FROM timetables';
    const params = [];
    
    if (query) {
      sql += ' WHERE name LIKE ?';
      params.push(`%${query}%`);
    }
    
    sql += ' ORDER BY created_at DESC';
    
    const [rows] = await pool.query(sql, params);
    res.json(rows);
  } catch (error) {
    console.error('Error searching timetables:', error);
    res.status(500).json({ error: 'Failed to search timetables' });
  }
});

// Get specific timetable by ID
app.get('/api/timetables/:id', async (req, res) => {
  const { id } = req.params;
  
  try {
    const [rows] = await pool.query(
      'SELECT id, name, csv_data, created_at FROM timetables WHERE id = ?',
      [id]
    );
    
    if (rows.length === 0) {
      return res.status(404).json({ error: 'Timetable not found' });
    }
    
    const timetable = rows[0];
    const data = csvToJson(timetable.csv_data);
    
    res.json({
      id: timetable.id,
      name: timetable.name,
      data,
      createdAt: timetable.created_at
    });
  } catch (error) {
    console.error('Error fetching timetable:', error);
    res.status(500).json({ error: 'Failed to fetch timetable' });
  }
});

// Get all timetables (paginated)
app.get('/api/timetables', async (req, res) => {
  const { page = 1, limit = 10 } = req.query;
  const offset = (page - 1) * limit;
  
  try {
    // Get paginated results
    const [rows] = await pool.query(
      'SELECT id, name, created_at FROM timetables ORDER BY created_at DESC LIMIT ? OFFSET ?',
      [parseInt(limit), parseInt(offset)]
    );
    
    // Get total count
    const [countRows] = await pool.query(
      'SELECT COUNT(*) as total FROM timetables'
    );
    
    res.json({
      data: rows,
      pagination: {
        page: parseInt(page),
        limit: parseInt(limit),
        total: countRows[0].total,
        totalPages: Math.ceil(countRows[0].total / limit)
      }
    });
  } catch (error) {
    console.error('Error fetching timetables:', error);
    res.status(500).json({ error: 'Failed to fetch timetables' });
  }
});

const PORT = process.env.PORT || 5000;
app.listen(PORT, () => {
  console.log(`Server running on port ${PORT}`);
  console.log(`Connected to MySQL database: ${dbConfig.database}`);
});