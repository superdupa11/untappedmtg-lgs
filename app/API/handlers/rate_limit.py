from slowapi import Limiter
from slowapi.util import get_remote_address

# Separate module (not defined in api.py) so router files can import it without a circular
# import back to api.py, which is what wires it into the FastAPI app.
limiter = Limiter(key_func=get_remote_address)
