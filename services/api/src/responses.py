from fastapi.responses import JSONResponse


def json_response(status: int, body: dict):
    return JSONResponse(status_code=status, content=body, headers={"Cache-Control": "no-store"})


def error_response(status: int, message: str):
    return json_response(status, {"message": message})
