import sqlite3 as sql

def add_location(con, loc_id, loc_name, is_in_use = 1):
    cur = con.cursor()
    cur.execute('''
        INSERT INTO Locations (LocID, LocName, isInUse)
        VALUES (?, ?, ?);
    ''', (loc_id, loc_name, is_in_use))
    con.commit()
    cur.close()

def add_doctor(con, doc_id, doc_name, loc_id, is_partner = 1):
    cur = con.cursor()
    cur.execute('''
        INSERT INTO Doctors (DocID, DocName, LocID, isPartner)
        VALUES (?, ?, ?, ?);
    ''', (doc_id, doc_name, loc_id, is_partner))
    con.commit()
    cur.close()

def add_representative(con, rep_id, rep_name, loc_id, is_still_rep = 1):
    cur = con.cursor()
    cur.execute('''
        INSERT INTO Representatives (RepID, RepName, LocID, isStillRep)
        VALUES (?, ?, ?, ?);
    ''', (rep_id, rep_name, loc_id, is_still_rep))
    con.commit()
    cur.close()

def add_medicine(con, med_id, med_name, is_still_produced = 1):
    cur = con.cursor()
    cur.execute('''
        INSERT INTO Medicines (MedID, MedName, isStillProduced)
        VALUES (?, ?, ?);
    ''', (med_id, med_name, is_still_produced))
    con.commit()
    cur.close()

def add_transaction(con, tra_id, med_id, doc_id, rep_id, loc_id, trans_date = 1):
    cur = con.cursor()
    cur.execute('''
        INSERT INTO Transactions (TraID, DocID, RepID, MedID, LocID, TransDate)
        VALUES (?, ?, ?, ?, ?, ?);
        ''', ( tra_id, doc_id, rep_id, med_id, loc_id, trans_date )
        )
    con.commit()
    cur.close()

def calculate_id(con, table):
    valid_tables = {
        "Locations" : "Loc",
        "Doctors" : "Doc",
        "Representatives" : "Rep",
        "Medicenes" : "Med",
        "Transactions" : "Tra"
    }

    if table not in valid_tables:
        print("Table Name Not Valid")
        return None
    
    cur = con.cursor()
    id_prefix = valid_tables[table]
    try:
        data = cur.execute(f"SELECT {id_prefix}ID FROM {table} ORDER BY {id_prefix} DESC")
        row = data.fetchone()
        if row is None:
            return f"{id_prefix}0001"
        
        current_max_id = row[0]
        integer_current_max_id = int(current_max_id[3:])
        new_max_id = f"{id_prefix}{integer_current_max_id + 1:03d}"
        return new_max_id
    
    finally:
        print("process over")

def inserting_location(con):
    loc_name = input("Enter location name: ")
    loc_id = calculate_id(con,"Locations")
    add_location(con, loc_id, loc_name)

def inserting_doctor(con):
    doc_name = input("Enter Doctor Name: ")
    loc_name = input("Enter Location Name")
    doc_id = calculate_id(con,"Doctors")

    cur = con.cursor()
    data = cur.execute("SELECT LocID FROM Locations WHERE LocName = (?) ", (loc_name,))
    row = data.fetchone()
    loc_id = row[0]

    add_doctor(con, doc_id, doc_name,loc_id)

if __name__ == "__main__":
    con = sql.connect("Rep_Transaciont")