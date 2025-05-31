import sqlite3 as sql

db_name = input("Enter Database Name: ")
con = sql.connect(db_name + ".db")

cur = con.cursor()

rep_name = input("Enter Represntative name: ").strip()
doc_names = cur.execute('''
                   SELECT 
                    DocName
                   FROM 
                    Transactions t
                   JOIN Doctors d ON t.DocID = d.DocID
                   JOIN Representatives r ON t.RepID = r.RepID
                   WHERE r.RepName = (?)
''',(rep_name,)).fetchall()


rep_doc_dict = {}
for row in doc_names:
    doc_name = row[0]
    data = cur.execute('''
                   SELECT
                    MedName,
                    SampleCount,
                    LocName,         
                    TraDate
                   FROM
                    Transactions t
                   JOIN Medicines m ON t.MedID = m.MedID
                   JOIN Locations l ON t.LocID = l.LocID
                   JOIN Doctors d ON t.DocID = d.DocID
                   JOIN Representatives r ON t.RepID = r.RepID
                   WHERE r.RepName = (?)
                   AND d.DocName = (?) 
''',(rep_name,doc_name))
    rep_doc_dict[doc_name] = []
    for r in data:
        rep_doc_dict[doc_name].append(r)

for row in rep_doc_dict:
    print(row,":",rep_doc_dict[row])