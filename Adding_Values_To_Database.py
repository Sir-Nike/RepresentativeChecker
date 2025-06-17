import sqlite3 as sql
from datetime import datetime

def adapt_datetime(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")

sql.register_adapter(datetime, adapt_datetime)

loc_err_msg = "Location name cannot be empty"
loc_input_msg = "Enter Location Name: "

def add_location(con, loc_id, loc_name, is_in_use = 1):
    with con:
        cur = con.cursor()
        cur.execute('''
            INSERT INTO Locations (LocID, LocName, isInUse)
            VALUES (?, ?, ?);
        ''', (loc_id, loc_name, is_in_use))
        con.commit()
        cur.close()

def add_doctor(con, doc_id, doc_name, loc_id, is_partner = 1):
    with con:
        cur = con.cursor()
        cur.execute('''
            INSERT INTO Doctors (DocID, DocName, LocID, isPartner)
            VALUES (?, ?, ?, ?);
        ''', (doc_id, doc_name, loc_id, is_partner))
        con.commit()
        cur.close()

def add_representative(con, rep_id, rep_name, loc_id, is_still_rep = 1):
    with con:
        cur = con.cursor()
        cur.execute('''
            INSERT INTO Representatives (RepID, RepName, LocID, isStillRep)
            VALUES (?, ?, ?, ?);
        ''', (rep_id, rep_name, loc_id, is_still_rep))
        con.commit()
        cur.close()

def add_medicine(con, med_id, med_name, is_still_produced = 1):
    with con:
        cur  = con.cursor()
        cur.execute('''
            INSERT INTO Medicines (MedID, MedName, isStillProduced)
            VALUES (?, ?, ?);
        ''', (med_id, med_name, is_still_produced))
        con.commit()
        cur.close()

def add_transaction(con, tra_id, rep_id, doc_id, med_id, sample_count, loc_id, tra_date):
    with con:
        cur = con.cursor()
        cur.execute('''
            INSERT INTO Transactions (TraID, RepID, DocID, MedID, SampleCount, LocID, TraDate)
            VALUES (?, ?, ?, ?, ?, ?, ?);
            ''', ( tra_id, rep_id, doc_id, med_id,sample_count, loc_id, tra_date )
            )
        con.commit()
        cur.close()

def add_requirement(con, req_id, rep_id, doc_id, med_id, sample_count, loc_id, req_date):
    with con:
        cur = con.cursor()
        cur.execute('''
            INSERT INTO Requirements (ReqID, RepID, DocID, MedID, SampleCount, LocID, ReqDate)
            VALUES  (?, ?, ?, ?, ?, ?, ?);
            ''', ( req_id, rep_id, doc_id, med_id,sample_count, loc_id, req_date )
            )

def calculate_id(con, table):
    with con:
        valid_tables = {
            "Locations" : "LOC",
            "Doctors" : "DOC",
            "Representatives" : "REP",
            "Medicines" : "MED",
            "Transactions" : "TRA",
            "Requirements" : "REQ"
        }

        if table not in valid_tables:
            print("Table Name Not Valid")
            return None
        
        cur = con.cursor()
        id_prefix = valid_tables[table]
        try:
            data = cur.execute(f"SELECT {id_prefix}ID FROM {table} ORDER BY {id_prefix}ID DESC")
            row = data.fetchone()
            if row is None:
                return f"{id_prefix}0001"
            
            current_max_id = row[0]
            integer_current_max_id = int(current_max_id[3:])
            new_max_id = f"{id_prefix}{integer_current_max_id + 1:04d}"
            return new_max_id
        
        finally:
            print("Generated ID")

def inserting_location(con):
    with con:
        loc_name = input(loc_input_msg)
        if not loc_name:    
            print(loc_err_msg)
            return None
        loc_id = calculate_id(con,"Locations")
        add_location(con, loc_id, loc_name)

def inserting_doctor(con):   
    with con:
        doc_name = input("Enter Doctor Name: ")
        if not doc_name:
            print("Doctor name cannot be empty")
            return None
        loc_name = input(loc_input_msg)
        if not loc_name:
            print(loc_err_msg)
            return None
        doc_id = calculate_id(con,"Doctors")

        cur = con.cursor()
        data = cur.execute("SELECT LocID FROM Locations WHERE LocName = (?) ", (loc_name,))
        row = data.fetchone()
        try:
            loc_id = row[0]
        except TypeError:
            print(f"There is no Location like {loc_name}")
            return None
        add_doctor(con, doc_id, doc_name,loc_id)

def inserting_representatives(con):
    with con:
        rep_name = input("Enter Representative Name: ")
        loc_name = input(loc_input_msg)
        rep_id = calculate_id(con,"Representatives")

        cur = con.cursor()
        data = cur.execute("SELECT LocID FROM Locations WHERE LocName = (?) ", (loc_name,))
        row = data.fetchone()
        try:
            loc_id = row[0]
        except TypeError:
            print(f"There is no Location like {loc_name}")
            return None

        add_representative(con, rep_id, rep_name,loc_id)

def inserting_medicines(con):
    med_name = input("Enter Medicine Name: ")
    med_id = calculate_id(con,"Medicines")

    add_medicine(con, med_id, med_name)

def inserting_transactions(con, rep_name, doc_name, med_name, sample_count, tra_date):
    with con:
        cur = con.cursor()
        tra_id = calculate_id(con,"Transactions")
        try:
            rep_data = cur.execute("SELECT RepID FROM Representatives WHERE RepName = (?)",(rep_name,))
            rep_id = rep_data.fetchone()[0]
        except TypeError:
            print("Representative not in database")
            return None
        
        try:
            doc_data = cur.execute("SELECT DocID FROM Doctors WHERE DocName = (?)",(doc_name,))
            doc_id = doc_data.fetchone()[0]
        except TypeError:
            print("Doctor not in database")
            return None
        
        try:
            med_data = cur.execute("SELECT MedID FROM Medicines WHERE MedName = (?)",(med_name,))
            med_id = med_data.fetchone()[0]
        except TypeError:
            print("Medicine not in database")
            return None
        
        try:
            rep_data = cur.execute("SELECT LocID FROM Representatives WHERE RepID = (?)",(rep_id,))
            rep_loc = rep_data.fetchone()[0]
            doc_data = cur.execute("SELECT LocID FROM Doctors WHERE DocID = (?)",(doc_id,))
            doc_loc = doc_data.fetchone()[0]
            if rep_loc != doc_loc:
                print("Representative and Doctor are not in the same location")
                return None
            loc_id = rep_loc
        except TypeError:
            print(loc_err_msg)
            return None
        
        add_transaction(con,tra_id,rep_id,doc_id,med_id,sample_count,loc_id,tra_date)

def inserting_requirements(con, rep_name, doc_name, med_name, sample_count, req_date):
    with con:
        cur = con.cursor()
        req_id = calculate_id(con,"Requirements")
        try:
            rep_data = cur.execute("SELECT RepID FROM Representatives WHERE RepName = (?)",(rep_name,))
            rep_id = rep_data.fetchone()[0]
        except TypeError:
            print("Representative not in database")
            return None
        
        try:
            doc_data = cur.execute("SELECT DocID FROM Doctors WHERE DocName = (?)",(doc_name,))
            doc_id = doc_data.fetchone()[0]
        except TypeError:
            print("Doctor not in database")
            return None
        
        try:
            med_data = cur.execute("SELECT MedID FROM Medicines WHERE MedName = (?)",(med_name,))
            med_id = med_data.fetchone()[0]
        except TypeError:
            print("Medicine not in database")
            return None
        
        try:
            rep_data = cur.execute("SELECT LocID FROM Representatives WHERE RepID = (?)",(rep_id,))
            rep_loc = rep_data.fetchone()[0]
            doc_data = cur.execute("SELECT LocID FROM Doctors WHERE DocID = (?)",(doc_id,))
            doc_loc = doc_data.fetchone()[0]
            if rep_loc != doc_loc:
                print("Representative and Doctor are not in the same location")
                return None
            loc_id = rep_loc
        except TypeError:
            print(loc_err_msg)
            return None
        
        add_requirement(con,req_id,rep_id,doc_id,med_id,sample_count,loc_id,req_date)


if __name__ == "__main__":
    try:
        database_name = input("Enter Name of db: ")
        if not database_name:
            print("Database name cannot be empty")
            exit(1)
        con = sql.connect(database_name+".db")
        while True:
            try:
                menu_text ='''Enter 1 to add location
Enter 2 to add doctor (Can Only be done once location done)
Enter 3 to add representative (Can Only be done once location done)
Enter 4 to add medicine
Enter 5 to add transaction (Can Only be done once all other tables filled)
Enter 6 to add requirement for employee (Can Only be done once all other tables filled)
Enter 7 to exit
Enter your choice: '''
                menu_id = int(input(menu_text))
                if menu_id == 1:
                    inserting_location(con)
                elif menu_id == 2:
                    inserting_doctor(con)
                elif menu_id == 3:
                    inserting_representatives(con)
                elif menu_id == 4:
                    inserting_medicines(con)
                elif menu_id == 5:
                    rep_name = input("Enter Representative Name: ")
                    if not rep_name:
                        print("Representative name cannot be empty")
                        continue
                    doc_name = input("Enter Doctor Name: ")
                    if not doc_name:
                        print("Doctor name cannot be empty")
                        continue
                    med_name = input("Enter Medicine Name: ")
                    if not med_name:
                        print("Medicine name cannot be empty")
                        continue
                    try:
                        sample_count = int(input("Enter Sample Count: "))
                        if sample_count < 0:
                            raise ValueError("Sample count cannot be negative")
                    except ValueError as e:
                        print(f"Invalid input: {e}")
                        continue
                    loc_name = input(loc_input_msg)
                    if not loc_name:
                        print(loc_err_msg)
                        continue
                    tra_date_str = input("Enter Date in format DD/MM/YYYY: ")
                    try:
                        tra_date = datetime.strptime(tra_date_str,"%d/%m/%Y").strftime("%Y-%m-%d")
                    except ValueError as e:
                        print(f"invalid date format: {e}")
                        continue
                    inserting_transactions(con, rep_name, doc_name, med_name, sample_count, tra_date)
                elif menu_id == 6:
                    rep_name = input("Enter Representative Name: ")
                    if not rep_name:
                        print("Representative name cannot be empty")
                        continue
                    doc_name = input("Enter Doctor Name: ")
                    if not doc_name:
                        print("Doctor name cannot be empty")
                        continue
                    med_name = input("Enter Medicine Name: ")
                    if not med_name:
                        print("Medicine name cannot be empty")
                        continue
                    try:
                        sample_count = int(input("Enter Sample Count: "))
                        if sample_count < 0:
                            raise ValueError("Sample count cannot be negative")
                    except ValueError as e:
                        print(f"Invalid input: {e}")
                        continue
                    loc_name = input(loc_input_msg)
                    if not loc_name:
                        print(loc_err_msg)
                        continue
                    req_date_str = input("Enter Date in format DD/MM/YYYY: ")
                    try:
                        req_date = datetime.strptime(req_date_str,"%d/%m/%Y").strftime("%Y-%m-%d")
                    except ValueError as e:
                        print(f"invalid date format: {e}")
                        continue
                    inserting_requirements(con, rep_name, doc_name, med_name, sample_count, req_date)
                elif menu_id == 7:
                    print("Exiting the program")
                    break
                else:
                    print("Wrong Input, enter between 1 to 7")
            except sql.Error as e:
                print(f"An error occurred: {e}")
                continue
            except ValueError as e:
                print(f"Invalid input: {e}")
                continue
    except sql.Error as e:
        print(f"An error occurred: {e}")
    finally:
        if con:
            con.close()