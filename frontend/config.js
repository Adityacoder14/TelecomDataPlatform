/*
   Frontend settings.

   apiUrl = where the FastAPI backend is.
   - Local development (Live Server + Uvicorn): http://127.0.0.1:8001
   - Docker replaces this file with one that uses "/api".
*/
window.TMS_CONFIG = {
    apiUrl: "http://127.0.0.1:8001"
};
