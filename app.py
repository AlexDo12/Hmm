from flask import Flask, request, jsonify, render_template_string
import psycopg2
from psycopg2.extras import RealDictCursor
import anthropic
import os
import dotenv

dotenv.load_dotenv()

app = Flask(__name__)

# Database configuration
DB_CONFIG = {
    'dbname': os.environ.get('DB_NAME', 'your_database'),
    'user': os.environ.get('DB_USER', 'your_user'),
    'password': os.environ.get('DB_PASSWORD', 'your_password'),
    'host': os.environ.get('DB_HOST', 'localhost'),
    'port': int(os.environ.get('DB_PORT', 5432))
}

# Initialize Anthropic client
client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))

def get_db_connection():
    """Create a database connection"""
    return psycopg2.connect(**DB_CONFIG, cursor_factory=RealDictCursor)

def query_database(query):
    """Execute a SQL query and return results"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(query)
        results = cur.fetchall()
        cur.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Database error: {e}")
        raise Exception(f"Database error: {str(e)}")

def get_table_schema():
    """Get the schema of the perfdata table"""
    schema_query = """
    SELECT column_name, data_type 
    FROM information_schema.columns 
    WHERE table_name = 'perfdata'
    ORDER BY ordinal_position;
    """
    return query_database(schema_query)

def generate_chart_data(results, chart_type):
    """Generate Chart.js compatible data from query results"""
    if not results or len(results) == 0:
        print("No results to generate chart from")
        return None
    
    keys = list(results[0].keys())
    if len(keys) < 2:
        print(f"Not enough columns for chart. Keys: {keys}")
        return None
    
    print(f"Generating chart with type: {chart_type}, columns: {keys}")
    
    # Find label column (first non-numeric column) and value column (first numeric column)
    label_key = None
    value_key = None
    
    for key in keys:
        first_value = results[0][key]
        if first_value is None:
            continue
            
        # Try to determine if this column is numeric
        try:
            float(first_value)
            if value_key is None:  # Use first numeric column as value
                value_key = key
        except (ValueError, TypeError):
            if label_key is None:  # Use first non-numeric column as label
                label_key = key
    
    # Fallback: if no numeric column found, use last column as value
    if value_key is None:
        value_key = keys[-1]
    
    # Fallback: if no label column found, use first column as label
    if label_key is None:
        label_key = keys[0]
    
    # Extract labels and values
    labels = []
    values = []
    for row in results:
        # Create label (combine multiple text columns if needed)
        if len(keys) > 2 and label_key in keys[:2]:
            # Combine first text columns for better labels (e.g., "Dell XPS 15")
            label_parts = []
            for k in keys:
                if k == value_key:
                    break
                val = str(row[k]) if row[k] is not None else ''
                if val:
                    label_parts.append(val)
            labels.append(' '.join(label_parts))
        else:
            labels.append(str(row[label_key]) if row[label_key] is not None else 'N/A')
        
        # Extract numeric value
        try:
            values.append(float(row[value_key]) if row[value_key] is not None else 0)
        except (ValueError, TypeError):
            values.append(0)
    
    # Generate colors
    colors = [
        'rgba(54, 162, 235, 0.8)',
        'rgba(255, 99, 132, 0.8)',
        'rgba(75, 192, 192, 0.8)',
        'rgba(255, 206, 86, 0.8)',
        'rgba(153, 102, 255, 0.8)',
        'rgba(255, 159, 64, 0.8)',
        'rgba(201, 203, 207, 0.8)',
        'rgba(83, 102, 255, 0.8)',
    ]
    
    chart_data = {
        'type': chart_type,
        'title': f'{value_key.replace("_", " ").title()} by {label_key.replace("_", " ").title()}',
        'data': {
            'labels': labels,
            'datasets': [{
                'label': value_key.replace("_", " ").title(),
                'data': values,
                'backgroundColor': colors * (len(values) // len(colors) + 1),
                'borderColor': colors * (len(values) // len(colors) + 1),
                'borderWidth': 2
            }]
        }
    }
    
    print(f"Chart data generated successfully: {len(labels)} labels, {len(values)} values")
    return chart_data

def generate_table_data(results):
    """Generate formatted table data from query results"""
    if not results or len(results) == 0:
        return None
    
    # Get column names from first result
    columns = list(results[0].keys())
    
    # Convert results to list of dicts
    rows = [dict(row) for row in results]
    
    table_data = {
        'title': f'Query Results ({len(rows)} rows)',
        'columns': columns,
        'rows': rows
    }
    
    return table_data

def chat_with_ai(user_message, conversation_history):
    """Send message to Claude and get SQL query + response"""
    
    # Get table schema for context
    try:
        schema = get_table_schema()
        if not schema or len(schema) == 0:
            return "Error: Could not retrieve database schema. Please check your database connection and ensure the 'perfdata' table exists.", None, None
        
        schema_text = "\n".join([f"- {col['column_name']}: {col['data_type']}" for col in schema])
    except Exception as e:
        return f"Error connecting to database: {str(e)}", None, None
    
    system_prompt = f"""You are a helpful assistant that can query a PostgreSQL database containing laptop performance data.

The database has a table called 'perfdata' with the following schema:
{schema_text}

CRITICAL INSTRUCTIONS FOR VISUALIZATIONS:
When a user asks for a chart, graph, plot, or any visualization, you MUST include BOTH of these in your FIRST response:
1. SQL_QUERY: <the query>
2. CHART_REQUEST: <chart_type>

Do NOT wait for results. Include CHART_REQUEST immediately when you see keywords like:
- "chart", "graph", "plot", "visualize", "show", "display"
- "bar chart", "line graph", "pie chart", etc.

Chart types available: bar, line, pie, doughnut

Example response format for visualizations:
SQL_QUERY: SELECT manufacturer, AVG(cpu_score) FROM perfdata GROUP BY manufacturer LIMIT 10
CHART_REQUEST: bar

Now I'll execute this query and create a bar chart for you.

WORKFLOW:
1. If user wants a visualization → Include SQL_QUERY AND CHART_REQUEST in same response
2. If user wants a table/list → Include SQL_QUERY AND TABLE_REQUEST: true in same response  
3. If user wants just an answer → Include SQL_QUERY only
4. After query executes, provide natural language explanation

Important:
- Only generate SELECT queries (no INSERT, UPDATE, DELETE)
- Use proper PostgreSQL syntax
- For charts, limit data to 20 items or less for readability (use LIMIT)
- For tables, limit to 50 rows for readability (use LIMIT)"""

    # Build messages
    messages = conversation_history + [{"role": "user", "content": user_message}]
    
    # First call to Claude
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=1024,
        system=system_prompt,
        messages=messages
    )
    
    assistant_message = response.content[0].text
    
    # Debug: Print Claude's first response
    print(f"\n=== CLAUDE'S FIRST RESPONSE ===")
    print(assistant_message)
    print(f"=== END FIRST RESPONSE ===\n")
    
    # Check if Claude wants to query the database
    if "SQL_QUERY:" in assistant_message:
        # Extract SQL query
        sql_start = assistant_message.find("SQL_QUERY:") + len("SQL_QUERY:")
        sql_end = assistant_message.find("\n", sql_start)
        if sql_end == -1:
            sql_end = len(assistant_message)
        sql_query = assistant_message[sql_start:sql_end].strip()
        
        # Check if chart is requested
        chart_type = None
        if "CHART_REQUEST:" in assistant_message:
            chart_start = assistant_message.find("CHART_REQUEST:") + len("CHART_REQUEST:")
            chart_end = assistant_message.find("\n", chart_start)
            if chart_end == -1:
                chart_end = len(assistant_message)
            chart_type = assistant_message[chart_start:chart_end].strip().lower()
            print(f"Chart type detected: {chart_type}")
        else:
            print("WARNING: No CHART_REQUEST found in assistant message")
        
        # Check if table is requested
        table_requested = "TABLE_REQUEST:" in assistant_message
        
        # Execute the query
        try:
            results = query_database(sql_query)
        except Exception as e:
            return f"Error executing query: {str(e)}", sql_query, None, None, None
        
        # Send results back to Claude for natural language response
        messages.append({"role": "assistant", "content": assistant_message})
        messages.append({
            "role": "user", 
            "content": f"Query results:\n{results}\n\nPlease provide a natural language answer based on these results."
        })
        
        final_response = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=1024,
            system=system_prompt,
            messages=messages
        )
        
        # Generate chart data if requested
        chart_data = None
        if chart_type and results:
            print(f"Chart requested: type={chart_type}, result_count={len(results)}")
            chart_data = generate_chart_data(results, chart_type)
            if chart_data:
                print("Chart data successfully created")
            else:
                print("WARNING: Chart data generation returned None")
        
        # Generate table data if requested
        table_data = None
        if table_requested and results:
            table_data = generate_table_data(results)
        
        return final_response.content[0].text, sql_query, results, chart_data, table_data
    
    return assistant_message, None, None, None, None

# Simple HTML template for the chat interface
HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Laptop Database Chatbot</title>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.0/chart.umd.min.js"></script>
    <style>
        body { font-family: Arial, sans-serif; max-width: 1200px; margin: 50px auto; padding: 20px; }
        #chat-container { 
            border: 1px solid #ccc; 
            height: 600px; 
            min-height: 300px;
            max-height: 90vh;
            overflow-y: scroll; 
            padding: 10px; 
            margin-bottom: 10px;
            resize: both;
            overflow: auto;
        }
        .message { margin: 10px 0; padding: 15px; border-radius: 5px; line-height: 1.6; white-space: pre-wrap; }
        .user { background-color: #e3f2fd; text-align: right; }
        .assistant { background-color: #f5f5f5; }
        .assistant strong { color: #1976d2; font-weight: 600; }
        .assistant em { color: #666; font-style: italic; }
        
        /* Chart styling */
        .chart-container {
            background-color: white;
            padding: 20px;
            margin: 10px 0;
            border-radius: 8px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        }
        .chart-container canvas {
            max-height: 400px;
        }
        
        /* Table styling */
        .data-table-container {
            background-color: white;
            padding: 15px;
            margin: 10px 0;
            border-radius: 8px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            overflow-x: auto;
        }
        .data-table {
            width: 100%;
            border-collapse: collapse;
            font-size: 14px;
        }
        .data-table th {
            background-color: #1976d2;
            color: white;
            padding: 12px 8px;
            text-align: left;
            font-weight: 600;
            border-bottom: 2px solid #1565c0;
        }
        .data-table td {
            padding: 10px 8px;
            border-bottom: 1px solid #e0e0e0;
        }
        .data-table tr:hover {
            background-color: #f5f5f5;
        }
        .data-table tr:last-child td {
            border-bottom: none;
        }
        .data-table-title {
            font-weight: 600;
            font-size: 16px;
            margin-bottom: 10px;
            color: #333;
        }
        .sql-query { background-color: #fff3cd; padding: 10px; margin: 10px 0; font-family: monospace; font-size: 12px; }
        #user-input { width: 80%; padding: 10px; }
        #send-btn { padding: 10px 20px; }
        
        /* Loading animation */
        .loading {
            display: inline-block;
            background-color: #f5f5f5;
        }
        .loading-dots {
            display: inline-flex;
            gap: 4px;
            align-items: center;
        }
        .loading-dots span {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background-color: #666;
            animation: bounce 1.4s infinite ease-in-out both;
        }
        .loading-dots span:nth-child(1) { animation-delay: -0.32s; }
        .loading-dots span:nth-child(2) { animation-delay: -0.16s; }
        
        @keyframes bounce {
            0%, 80%, 100% { transform: scale(0); opacity: 0.5; }
            40% { transform: scale(1); opacity: 1; }
        }
    </style>
</head>
<body>
    <h1>Test</h1>
    <div id="chat-container"></div>
    <input type="text" id="user-input" placeholder="Ask about laptop performance data..." />
    <button id="send-btn">Send</button>

    <script>
        const chatContainer = document.getElementById('chat-container');
        const userInput = document.getElementById('user-input');
        const sendBtn = document.getElementById('send-btn');
        let conversationHistory = [];

        function addMessage(content, isUser, sqlQuery = null, chartData = null, tableData = null) {
            const messageDiv = document.createElement('div');
            messageDiv.className = `message ${isUser ? 'user' : 'assistant'}`;
            
            if (!isUser) {
                // Format assistant messages with HTML
                messageDiv.innerHTML = formatMarkdown(content);
            } else {
                messageDiv.textContent = content;
            }
            
            chatContainer.appendChild(messageDiv);
            
            if (sqlQuery) {
                const sqlDiv = document.createElement('div');
                sqlDiv.className = 'sql-query';
                sqlDiv.textContent = `SQL: ${sqlQuery}`;
                chatContainer.appendChild(sqlDiv);
            }
            
            // Add table if provided
            if (tableData) {
                console.log('Table data received:', tableData);
                createTable(tableData);
            }
            
            // Add chart if provided
            if (chartData) {
                console.log('Chart data received:', chartData);
                createChart(chartData);
            } else {
                console.log('No chart data in response');
            }
            
            chatContainer.scrollTop = chatContainer.scrollHeight;
            return messageDiv;
        }

        function createTable(tableData) {
            const tableContainer = document.createElement('div');
            tableContainer.className = 'data-table-container';
            
            if (tableData.title) {
                const title = document.createElement('div');
                title.className = 'data-table-title';
                title.textContent = tableData.title;
                tableContainer.appendChild(title);
            }
            
            const table = document.createElement('table');
            table.className = 'data-table';
            
            // Create header
            const thead = document.createElement('thead');
            const headerRow = document.createElement('tr');
            tableData.columns.forEach(col => {
                const th = document.createElement('th');
                th.textContent = col.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase());
                headerRow.appendChild(th);
            });
            thead.appendChild(headerRow);
            table.appendChild(thead);
            
            // Create body
            const tbody = document.createElement('tbody');
            tableData.rows.forEach(row => {
                const tr = document.createElement('tr');
                tableData.columns.forEach(col => {
                    const td = document.createElement('td');
                    let value = row[col];
                    
                    // Format values
                    if (value === null || value === undefined) {
                        value = '-';
                    } else if (typeof value === 'number') {
                        // Format numbers with commas
                        if (Number.isInteger(value)) {
                            value = value.toLocaleString();
                        } else {
                            value = value.toLocaleString(undefined, { maximumFractionDigits: 2 });
                        }
                    }
                    
                    td.textContent = value;
                    tr.appendChild(td);
                });
                tbody.appendChild(tr);
            });
            table.appendChild(tbody);
            
            tableContainer.appendChild(table);
            chatContainer.appendChild(tableContainer);
            chatContainer.scrollTop = chatContainer.scrollHeight;
        }

        function createChart(chartData) {
            if (!chartData || !chartData.data || !chartData.data.labels) {
                console.error('Invalid chart data:', chartData);
                return;
            }
            
            const chartContainer = document.createElement('div');
            chartContainer.className = 'chart-container';
            
            const canvas = document.createElement('canvas');
            // Use more unique ID with random component to avoid conflicts
            const chartId = 'chart-' + Date.now() + '-' + Math.random().toString(36).substr(2, 9);
            canvas.id = chartId;
            
            chartContainer.appendChild(canvas);
            chatContainer.appendChild(chartContainer);
            
            // Add a small delay to ensure DOM is ready
            setTimeout(() => {
                try {
                    const ctx = canvas.getContext('2d');
                    new Chart(ctx, {
                        type: chartData.type,
                        data: chartData.data,
                        options: {
                            responsive: true,
                            maintainAspectRatio: true,
                            plugins: {
                                legend: {
                                    display: chartData.data.datasets.length > 1,
                                    position: 'top',
                                },
                                title: {
                                    display: true,
                                    text: chartData.title || 'Data Visualization',
                                    font: { size: 16, weight: 'bold' }
                                }
                            },
                            scales: chartData.type !== 'pie' && chartData.type !== 'doughnut' ? {
                                y: {
                                    beginAtZero: true
                                }
                            } : {}
                        }
                    });
                } catch (error) {
                    console.error('Error creating chart:', error);
                    chartContainer.innerHTML = '<p style="color: red; padding: 20px;">Error rendering chart</p>';
                }
            }, 100);
            
            chatContainer.scrollTop = chatContainer.scrollHeight;
        }

        function formatMarkdown(text) {
            // Convert markdown-style formatting to HTML
            let formatted = text;
            
            // Bold text: **text** -> <strong>text</strong>
            formatted = formatted.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
            
            // Italic text: *text* -> <em>text</em>
            formatted = formatted.replace(/\*(.+?)\*/g, '<em>$1</em>');
            
            // Convert numbered lists with better formatting
            formatted = formatted.replace(/^(\d+)\.\s*\*\*(.+?)\*\*(.+?)$/gm, 
                '<div style="margin: 8px 0;"><strong style="color: #1976d2;">$1. $2</strong>$3</div>');
            
            // Convert regular numbered lists
            formatted = formatted.replace(/^(\d+)\.\s+(.+)$/gm, 
                '<div style="margin: 5px 0; padding-left: 10px;">$1. $2</div>');
            
            // Add spacing after question marks (new paragraphs)
            formatted = formatted.replace(/\?\s+/g, '?<br><br>');
            
            // Add spacing for better readability between sentences
            formatted = formatted.replace(/\.\s+([A-Z])/g, '.<br><br>$1');
            
            return formatted;
        }

        function showLoading() {
            const loadingDiv = document.createElement('div');
            loadingDiv.className = 'message assistant loading';
            loadingDiv.id = 'loading-indicator';
            loadingDiv.innerHTML = '<div class="loading-dots"><span></span><span></span><span></span></div>';
            chatContainer.appendChild(loadingDiv);
            chatContainer.scrollTop = chatContainer.scrollHeight;
            return loadingDiv;
        }

        function removeLoading() {
            const loadingDiv = document.getElementById('loading-indicator');
            if (loadingDiv) {
                loadingDiv.remove();
            }
        }

        async function sendMessage() {
            const message = userInput.value.trim();
            if (!message) return;

            addMessage(message, true);
            userInput.value = '';
            sendBtn.disabled = true;
            
            // Show loading indicator
            showLoading();

            try {
                const response = await fetch('/chat', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ 
                        message: message,
                        history: conversationHistory
                    })
                });

                const data = await response.json();
                
                console.log('Server response:', data);
                console.log('Chart data in response:', data.chart_data);
                
                // Remove loading indicator
                removeLoading();
                
                addMessage(data.response, false, data.sql_query, data.chart_data, data.table_data);
                conversationHistory = data.history;
                
            } catch (error) {
                removeLoading();
                addMessage('Error: Could not connect to server', false);
            } finally {
                sendBtn.disabled = false;
            }
        }

        sendBtn.addEventListener('click', sendMessage);
        userInput.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') sendMessage();
        });
    </script>
</body>
</html>
"""

@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route('/chat', methods=['POST'])
def chat():
    data = request.json
    user_message = data.get('message')
    history = data.get('history', [])
    
    response, sql_query, results, chart_data, table_data = chat_with_ai(user_message, history)
    
    # Debug logging
    print(f"Response prepared - chart_data: {chart_data is not None}, table_data: {table_data is not None}")
    if chart_data:
        print(f"Chart data keys: {chart_data.keys()}")
    
    # Update history
    history.append({"role": "user", "content": user_message})
    history.append({"role": "assistant", "content": response})
    
    return jsonify({
        'response': response,
        'sql_query': sql_query,
        'chart_data': chart_data,
        'table_data': table_data,
        'history': history
    })

if __name__ == '__main__':
    app.run(debug=True, port=5000)