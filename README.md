# Asistente para Nova Industrial
- **Demo:** https://nova-asistente-5k11.onrender.com. El código de acceso se envía por separado. Tras un rato sin uso, puede tardar un minuto en abrir.
- Responde a los agentes con citas de siete documentos sintéticos, consulta pedidos y registra casos en un CRM simulado. Los montos están en pesos mexicanos.
- El pipeline lee los PDF de tres fichas, dos políticas y dos contratos, y usa OCR en las páginas escaneadas.
- Elegí PostgreSQL porque reúne los permisos por región y cliente con la búsqueda por palabras y por significado. Los contratos se consultan aparte, con la llamada verificada.
- La IA redacta. El código calcula los plazos y decide si manda el contrato o la política.
- El agente confirma cada cambio en el CRM. El identificador se crea antes del envío, así que un corte de red no duplica el caso.
- **Fuera de la demo:** Entra ID, Dynamics 365 y el ERP reales, porque requieren accesos de la empresa; facturas e inventario, porque estas consultas no los necesitan.
- **En local** (Python 3.12 en un entorno virtual y Node.js 22.12 o superior): `pip install -r requirements.txt`, `npm --prefix web ci`, `npm --prefix web run build`, `python iniciar.py` y abrir http://127.0.0.1:8100.
- **Con IA:** copia `.env.example` como `.env` y agrega una clave gratuita de Gemini en `GEMINI_CLAVE`. Sin clave, funciona con reglas y búsqueda por palabras.
