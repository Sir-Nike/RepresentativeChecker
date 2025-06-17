import sqlite3 as sql

def create_locations_table(con):
    cur = con.cursor()
    cur.execute('''
                   CREATE TABLE IF NOT EXISTS Locations (
                    LocID TEXT PRIMARY KEY NOT NULL,
                    LocName TEXT NOT NULL UNIQUE,
                    isInUse INTEGER NOT NULL);''')
    con.commit()
    cur.close()

def create_doctors_table(con):
    cur = con.cursor()
    cur.execute('''
                   CREATE TABLE IF NOT EXISTS Doctors (
                    DocID TEXT PRIMARY KEY NOT NULL,
                    DocName TEXT NOT NULL UNIQUE,
                    LocID TEXT NOT NULL,
                    isPartner INTEGER NOT NULL,
                    FOREIGN KEY (LocID) REFERENCES Locations(LocID));
                ''')
    con.commit()
    cur.close()

def create_representatives_table(con):
    cur = con.cursor()
    cur.execute('''
                   CREATE TABLE IF NOT EXISTS Representatives (
                    RepID TEXT PRIMARY KEY NOT NULL,
                    RepName TEXT NOT NULL UNIQUE,
                    LocID TEXT NOT NULL,
                    isStillRep INTEGER NOT NULL,
                    FOREIGN KEY (LocID) REFERENCES Locations(LocID));
                ''')
    con.commit()
    cur.close()

def create_medicenes_table(con):
    cur = con.cursor()
    cur.execute('''
                   CREATE TABLE IF NOT EXISTS Medicines (
                    MedID TEXT PRIMARY KEY NOT NULL,
                    MedName TEXT NOT NULL UNIQUE,
                    isStillProduced INTEGER NOT NULL);''')
    con.commit()
    cur.close()

def create_transactions_table(con):
    cur = con.cursor()
    cur.execute('''
                   CREATE TABLE IF NOT EXISTS Transactions (
                    TraID TEXT PRIMARY KEY NOT NULL,
                    RepID TEXT NOT NULL,
                    DocID TEXT NOT NULL,
                    MedID TEXT NOT NULL,
                    SampleCount INTEGER NOT NULL,
                    LocID TEXT NOT NULL,
                    TraDate TEXT NOT NULL,
                    FOREIGN KEY (DocID) REFERENCES Doctors(DocID),
                    FOREIGN KEY (RepID) REFERENCES Representatives(RepID),
                    FOREIGN KEY (MedID) REFERENCES Medicines(MedID),
                    FOREIGN KEY (LocID) REFERENCES Locations(LocID));''')
    con.commit()
    cur.close()

def create_requirements_table(con):
    cur = con.cursor()
    cur.execute('''
                   CREATE TABLE IF NOT EXISTS Requirements (
                    ReqID TEXT PRIMARY KEY NOT NULL,
                    RepID TEXT NOT NULL,
                    DocID TEXT NOT NULL,
                    MedID TEXT NOT NULL,
                    SampleCount INTEGER NOT NULL,
                    LocID TEXT NOT NULL,
                    ReqDate TEXT NOT NULL,
                    FOREIGN KEY (DocID) REFERENCES Doctors(DocID),
                    FOREIGN KEY (RepID) REFERENCES Representatives(RepID),
                    FOREIGN KEY (MedID) REFERENCES Medicines(MedID),
                    FOREIGN KEY (LocID) REFERENCES Locations(LocID));''')
    con.commit()
    cur.close()


def create_database(db_name):
    con = sql.connect(db_name)
    create_locations_table(con)
    create_doctors_table(con)
    create_representatives_table(con)
    create_medicenes_table(con)
    create_transactions_table(con)
    create_requirements_table(con)
    con.close()

if __name__ == "__main__":
    db_name = input("Enter Name of db: ")
    create_database(db_name+".db")
    print("Database",db_name ," created successfully with all required tables.")