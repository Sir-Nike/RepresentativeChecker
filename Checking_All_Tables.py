import sqlite3 as sql

con = sql.connect('Test.db')
cur = con.cursor()
cur.execute("SELECT * FROM representatives")
rows = cur.fetchall()
print("Representatives:")
for row in rows:
    print(row)
cur.execute("SELECT * FROM doctors")
rows = cur.fetchall()
print("Doctors:")
for row in rows:
    print(row)
cur.execute("SELECT * FROM medicines")
rows = cur.fetchall()
print("Medicines:")
for row in rows:
    print(row)
cur.execute("SELECT * FROM locations")
rows = cur.fetchall()
print("Locations:")
for row in rows:
    print(row)
cur.execute("SELECT * FROM transactions")
rows = cur.fetchall()
print("Transactions:")
for row in rows:
    print(row)
cur.execute("SELECT * FROM requirements")
rows = cur.fetchall()
print("Requirements:")
for row in rows:
    print(row)
cur.close()
con.close()