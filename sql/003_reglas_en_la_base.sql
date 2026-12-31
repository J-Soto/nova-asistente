-- Estas reglas viven en la base para que ninguna ruta pueda olvidarlas.

-- Contrato y cláusulas: además del cliente activo, la conversación debe haber verificado a quien llama.
ALTER POLICY app_contrato ON contrato USING (
  id_cliente = ctx('cliente_activo') AND ctx('verificado') = 'si'
  AND EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = contrato.id_cliente));
ALTER POLICY app_clausula ON clausula USING (
  id_cliente = ctx('cliente_activo') AND ctx('verificado') = 'si'
  AND EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = clausula.id_cliente));

-- Auditoría: el evento se conserva, pero solo lo lee quien hoy puede ver a ese cliente.
-- Una denegación guarda únicamente lo que la persona pidió.
ALTER POLICY app_auditoria_lee ON auditoria USING (
  id_actor = ctx('actor') AND (id_cliente IS NULL OR evento = 'acceso_denegado_o_inexistente'
  OR EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = auditoria.id_cliente)));

-- Borradores: solo los agentes escriben casos.
ALTER POLICY app_borrador ON borrador_caso
  USING (id_actor = ctx('actor') AND id_cliente = ctx('cliente_activo')
         AND EXISTS (SELECT 1 FROM actor a WHERE a.id_actor = ctx('actor') AND a.rol = 'agente')
         AND EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = borrador_caso.id_cliente))
  WITH CHECK (id_actor = ctx('actor') AND id_cliente = ctx('cliente_activo')
         AND EXISTS (SELECT 1 FROM actor a WHERE a.id_actor = ctx('actor') AND a.rol = 'agente')
         AND EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = borrador_caso.id_cliente));

-- La persona aprueba una cuenta concreta del CRM, y el historial del caso no se edita.
ALTER TABLE borrador_caso ADD COLUMN id_cuenta_crm text, ADD COLUMN descripcion_previa text;
