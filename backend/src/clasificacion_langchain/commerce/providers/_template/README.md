# Plantilla para un proveedor nuevo (ej. Shopify)

1. Copia esta carpeta a `providers/<clave>/` (sin "_" inicial: el registro descubre las carpetas solas).
2. En `provider.py` implementa una clase con la interfaz `ports.provider.CommerceProvider`:
   `provider_key`, `tenant_id`, `capabilities()`, `execute_canonical(...)`, `contracts()`,
   `create_shopping_list(...)` y `send_whatsapp_message(...)` (lanza `ProviderError` si no aplica).
3. Expone `SPEC = ProviderSpec(key=..., label=..., fields=(ConfigField(...), ...), factory=..., capabilities=...)`.
   Los `fields` son el formulario de Tenant > Conexiones > Tienda (los de tipo `secret` se cifran y nunca se devuelven).
4. Agrega tu proveedor a la suite de contrato (`tests/test_fase22_commerce.py::PROVIDERS`) con su servidor simulado.
   Debe pasar exactamente las mismas pruebas que ClubHx y la API generica.

No hace falta tocar el motor, la API ni la UI.
