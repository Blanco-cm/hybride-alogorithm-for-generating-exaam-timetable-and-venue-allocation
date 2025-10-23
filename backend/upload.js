const express = require('express');
const multer = require('multer');
const mysql = require('mysql');
const cors = require('cors');

const app = express();
const port = 5011;

app.use(cors({
  origin: 'http://localhost:3000',
  methods: ['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS'],
  allowedHeaders: ['Content-Type', 'Authorization'],
  credentials: true
}));

app.use(express.json());

const db = mysql.createConnection({
  host: 'localhost',
  user: 'root',
  password: '',
  database: 'bigdata1',
  multipleStatements: false,
  connectTimeout: 10000,
});

db.connect((err) => {
  if (err) {
    console.error('MySQL connection error:', err);
    process.exit(1);
  } else {
    console.log('Connected to MySQL database');
  }
});

const storage = multer.memoryStorage();
const upload = multer({
  storage: storage,
  limits: {
    fileSize: 100 * 1024 * 1024
  }
});

// API endpoints:

app.get('/api/data/:database/:table', (req, res) => {
  const { database, table } = req.params;
  
  if (!/^[a-zA-Z_]+$/.test(table)) {
    return res.status(400).json({ error: 'Invalid table name' });
  }

  db.query(`SELECT * FROM ${database}.${table}`, (err, results) => {
    if (err) {
      console.error('Error fetching data:', err);
      return res.status(500).json({ error: 'Internal Server Error' });
    }
    res.json(results);
  });
});

// Upload endpoint
app.post('/api/upload', upload.single('file'), async (req, res) => {
  if (!req.file || !req.body.table) {
    return res.status(400).json({ error: 'Missing file or table' });
  }

  const table = req.body.table;
  const results = [];
  
  if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(table)) {
    return res.status(400).json({ error: 'Invalid table name' });
  }

  try {
    const bufferString = req.file.buffer.toString();
    const lines = bufferString.split('\n').filter(line => line.trim() !== '');
    
    if (lines.length < 2) {
      return res.status(400).json({ error: 'CSV file must have at least one header and one data row' });
    }

    const headers = lines[0].split(',').map(h => h.trim());
    
    for (let i = 1; i < lines.length; i++) {
      const values = lines[i].split(',');
      const row = {};
      headers.forEach((header, index) => {
        row[header] = values[index] ? values[index].trim() : '';
      });
      results.push(row);
    }

    if (results.length === 0) {
      return res.status(400).json({ error: 'No valid data found in CSV' });
    }

    const columns = Object.keys(results[0]);
    const values = results.map(row => Object.values(row));

    const batchSize = 10000;
    let insertedCount = 0;

    for (let i = 0; i < values.length; i += batchSize) {
      const batch = values.slice(i, i + batchSize);
      const placeholders = batch.map(() => `(${columns.map(() => '?').join(', ')})`).join(', ');
      const flatValues = batch.flat();

      const sql = `INSERT INTO ${table} (${columns.join(', ')}) VALUES ${placeholders} ON DUPLICATE KEY UPDATE ${columns.map(col => `${col} = VALUES(${col})`).join(', ')}`;
      
      await new Promise((resolve, reject) => {
        db.query(sql, flatValues, (err, result) => {
          if (err) {
            reject(err);
          } else {
            insertedCount += result.affectedRows;
            resolve();
          }
        });
      });
    }

    res.json({ 
      message: 'Upload successful',
      recordsInserted: insertedCount
    });

  } catch (error) {
    console.error('Upload error:', error);
    res.status(500).json({ 
      error: 'Failed to upload data',
      details: error.message 
    });
  }
});
/*
// Save modified data
app.post('/api/save-data', (req, res) => {
  const { table, data } = req.body;

  if (!table || !data) {
    return res.status(400).json({ error: 'Missing table or data' });
  }

  const savePromises = data.map(row => {
    return new Promise((resolve, reject) => {
      if (row.id) {
        const updates = Object.keys(row)
          .filter(key => key !== 'id')
          .map(key => `${key} = ?`)
          .join(', ');

        const values = Object.keys(row)
          .filter(key => key !== 'id')
          .map(key => row[key]);

        values.push(row.id); // Add ID for WHERE clause

        db.query(
          `UPDATE ?? SET ${updates} WHERE id = ?`,
          [table, ...values],
          (err) => {
            if (err) reject(err);
            else resolve();
          }
        );
      } else {
        // Optionally handle new row insertion
        const columns = Object.keys(row);
        const placeholders = columns.map(() => '?').join(', ');
        const values = columns.map(key => row[key]);

        db.query(
          `INSERT INTO ?? (${columns.join(', ')}) VALUES (${placeholders})`,
          [table, ...values],
          (err) => {
            if (err) reject(err);
            else resolve();
          }
        );
      }
    });
  });

  Promise.all(savePromises)
    .then(() => res.json({ message: 'Data saved successfully' }))
    .catch(err => {
      console.error('Error saving data:', err);
      res.status(500).json({ error: 'Failed to save data' });
    });
});
*/

// Save modified data
app.post('/api/save-data', async (req, res) => {
  const { table, updates = [], inserts = [] } = req.body;

  if (!table || (!updates.length && !inserts.length)) {
    return res.status(400).json({ error: 'Missing table or data' });
  }

  try {
    // Process updates
    if (updates.length > 0) {
      for (const row of updates) {
        if (!row.id) continue; // Skip if no ID

        const updates = Object.keys(row)
          .filter(key => key !== 'id')
          .map(key => `${key} = ?`)
          .join(', ');

        const values = Object.keys(row)
          .filter(key => key !== 'id')
          .map(key => row[key]);

        values.push(row.id); // Add ID for WHERE clause

        await new Promise((resolve, reject) => {
          db.query(
            `UPDATE ?? SET ${updates} WHERE id = ?`,
            [table, ...values],
            (err) => {
              if (err) reject(err);
              else resolve();
            }
          );
        });
      }
    }

    // Process inserts
    if (inserts.length > 0) {
      if (inserts[0].id) {
        // If there's an ID but it was marked as insert, it might be a mistake
        console.warn('Insert data contains ID fields');
      }

      const columns = Object.keys(inserts[0]);
      const placeholders = inserts.map(() => `(${columns.map(() => '?').join(', ')})`).join(', ');
      const values = inserts.flatMap(row => columns.map(col => row[col]));

      await new Promise((resolve, reject) => {
        db.query(
          `INSERT INTO ?? (${columns.join(', ')}) VALUES ${placeholders}`,
          [table, ...values],
          (err) => {
            if (err) reject(err);
            else resolve();
          }
        );
      });
    }

    res.json({ 
      message: `Data saved successfully (${updates.length} updated, ${inserts.length} inserted)`
    });
  } catch (err) {
    console.error('Error saving data:', err);
    res.status(500).json({ 
      error: 'Failed to save data',
      details: err.message 
    });
  }
});
// Additional endpoints...

// Start server
app.listen(port, () => {
  console.log(`Server running on http://localhost:${port}`);
});

// Graceful shutdown
process.on('SIGTERM', () => {
  db.end();
  server.close(() => {
    console.log('Server closed');
    process.exit(0);
  });
});
app.post('/api/clear-data', (req, res) => {
  const { table } = req.body;

  if (!table) {
    return res.status(400).json({ error: 'Missing table name' });
  }

  db.query(`DELETE FROM ??`, [table], (err, result) => {
    if (err) {
      console.error('Error clearing data:', err);
      return res.status(500).json({ error: 'Internal Server Error' });
    }
    res.json({ message: 'Data cleared successfully', affectedRows: result.affectedRows });
  });
});