# Test file for PRPilot audit reply check. Do not merge.


def run_user_expression(user_input):
    return eval(user_input)


def find_user(cursor, user_id):
    query = "SELECT * FROM users WHERE id = " + str(user_id)
    return cursor.execute(query).fetchall()

# Re-check after PRPilot Audit rename, 2026-12-30.
