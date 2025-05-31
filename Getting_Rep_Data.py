import sqlite3 as sql

def get_doctor_names(con, rep_name):
    cur = con.cursor()
    doc_names = cur.execute('''
                   SELECT 
                    DocName
                   FROM 
                    Transactions t
                   JOIN Doctors d ON t.DocID = d.DocID
                   JOIN Representatives r ON t.RepID = r.RepID
                   WHERE r.RepName = (?)
    ''',(rep_name,)).fetchall()
    return doc_names

def get_representative_dictionary(con, doc_names, rep_name):
    cur = con.cursor()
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
            
    return rep_doc_dict

if __name__ == "__main__":
    db_name = input("Enter Database Name: ")
    con = sql.connect(db_name + ".db")
    rep_name = input("Enter Represntative name: ").strip()

    doctor_names = get_doctor_names(con,rep_name)
    represntative_dictionary = get_representative_dictionary(con,doctor_names,rep_name)
    print(represntative_dictionary)