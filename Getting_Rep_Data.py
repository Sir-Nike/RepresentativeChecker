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

def get_requirement_dictionary(con, doc_names, rep_name):
    cur = con.cursor()
    req_doc_dict = {}
    for row in doc_names:
        doc_name = row[0]
        data = cur.execute('''
                    SELECT
                        MedName,
                        SampleCount,
                        LocName,         
                        ReqDate
                    FROM
                        Requirements req
                    JOIN Medicines m ON req.MedID = m.MedID
                    JOIN Locations l ON req.LocID = l.LocID
                    JOIN Doctors d ON req.DocID = d.DocID
                    JOIN Representatives r ON req.RepID = r.RepID
                    WHERE r.RepName = (?)
                    AND d.DocName = (?) 
    ''',(rep_name,doc_name))
        req_doc_dict[doc_name] = []
        for r in data:
            req_doc_dict[doc_name].append(r)
            
    return req_doc_dict

def compare_requirements_and_representatives(represntative_dictionary, requirement_dictionary):
    print("\n--- Comparison Results ---")
    for doctor in requirement_dictionary:
        req_entries = requirement_dictionary.get(doctor, [])
        rep_entries = represntative_dictionary.get(doctor, [])

        # Convert to sets of tuples for easier comparison
        req_set = set(req_entries)
        rep_set = set(rep_entries)

        # Requirements not fulfilled
        missing_in_rep = req_set - rep_set
        if missing_in_rep:
            print(f"\nDoctor: {doctor} - Requirements not fulfilled:")
            for entry in missing_in_rep:
                print(f"  Required: Medicine: {entry[0]}, Sample Count: {entry[1]}, Location: {entry[2]}, Date: {entry[3]}")

        # Extra samples given not in requirements
        extra_in_rep = rep_set - req_set
        if extra_in_rep:
            print(f"\nDoctor: {doctor} - Extra samples given (not required):")
            for entry in extra_in_rep:
                print(f"  Given: Medicine: {entry[0]}, Sample Count: {entry[1]}, Location: {entry[2]}, Date: {entry[3]}")

        # Check for partial mismatches (e.g., medicine matches but count/location/date doesn't)
        for req in req_entries:
            matches = [rep for rep in rep_entries if rep[0] == req[0]]
            if matches and req not in matches:
                print(f"\nDoctor: {doctor} - Partial mismatch for Medicine: {req[0]}")
                print(f"  Required: {req}")
                print(f"  Given: {matches}")

if __name__ == "__main__":
    db_name = input("Enter Database Name: ")
    con = sql.connect(db_name + ".db")
    rep_name = input("Enter Represntative name: ").strip()

    doctor_names = get_doctor_names(con,rep_name)
    represntative_dictionary = get_representative_dictionary(con,doctor_names,rep_name)

    requirement_dictionary = get_requirement_dictionary(con,doctor_names,rep_name)
    print(represntative_dictionary)
    print(requirement_dictionary)
    con.close()

    print("\nRequirements:")
    for i in requirement_dictionary:
        print(f"Doctor: {i}")
        for j in requirement_dictionary[i]:
            print(f"Medicine: {j[0]}, Sample Count: {j[1]}, Location: {j[2]}, Date: {j[3]}")

    compare_requirements_and_representatives(represntative_dictionary, requirement_dictionary)