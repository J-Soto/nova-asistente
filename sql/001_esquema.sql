-- Esquema de la demo. Los permisos viven aquí: la aplicación usa el rol nova_app,
-- que no es dueño de las tablas ni puede saltarse las reglas por fila.
-- La identidad se fija por transacción con set_config('app.actor' | 'app.cliente_activo', ..., true).
CREATE EXTENSION IF NOT EXISTS vector;

-- Quita tildes antes de buscar: «devolucion» debe encontrar «devolución».
CREATE FUNCTION sin_tildes(t text) RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT translate(lower(t), 'áéíóúüñ', 'aeiouun') $$;

CREATE FUNCTION ctx(clave text) RETURNS text LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.' || clave, true), '') $$;

CREATE TABLE cliente (
  id_cliente text PRIMARY KEY,
  razon_social text NOT NULL,
  region text NOT NULL,
  tipo_contrato text NOT NULL CHECK (tipo_contrato IN ('general','especial'))
);
CREATE TABLE actor (
  id_actor text PRIMARY KEY,
  nombre text NOT NULL,
  rol text NOT NULL CHECK (rol IN ('agente','cliente')),
  id_cliente text REFERENCES cliente,
  activo boolean NOT NULL DEFAULT true,
  CHECK ((rol = 'cliente') = (id_cliente IS NOT NULL))
);
CREATE TABLE actor_region (
  id_actor text REFERENCES actor,
  region text NOT NULL,
  vigente boolean NOT NULL DEFAULT true,
  PRIMARY KEY (id_actor, region)
);

CREATE TABLE lote_carga (
  id_lote text PRIMARY KEY,
  origen text NOT NULL,
  huella text NOT NULL,
  corte_origen timestamptz NOT NULL,
  cargado_en timestamptz NOT NULL DEFAULT now(),
  conteos jsonb NOT NULL
);
CREATE TABLE producto (
  sku text PRIMARY KEY,
  nombre text NOT NULL,
  categoria text NOT NULL,
  existencia_por_sucursal jsonb NOT NULL,
  cadena_frio boolean NOT NULL DEFAULT false
);
CREATE TABLE pedido (
  id_pedido text PRIMARY KEY,
  id_cliente text NOT NULL REFERENCES cliente,
  fecha date NOT NULL,
  estatus text NOT NULL CHECK (estatus IN ('registrado','surtido','en ruta','entregado','cancelado')),
  fecha_estimada_entrega date,
  fecha_entrega_real date,
  monto numeric(12,2) NOT NULL,
  sku text NOT NULL REFERENCES producto,
  corte_origen timestamptz NOT NULL,
  id_lote text NOT NULL REFERENCES lote_carga
);
CREATE TABLE cliente_equivalencia (
  id_cliente text PRIMARY KEY REFERENCES cliente,
  id_cuenta_crm text NOT NULL UNIQUE,
  estado text NOT NULL CHECK (estado IN ('verificada','pendiente'))
);

CREATE TABLE cobertura_contrato (
  id_cliente text PRIMARY KEY REFERENCES cliente,
  estado text NOT NULL CHECK (estado IN ('verificado','sin_contrato_confirmado','pendiente'))
);
CREATE TABLE contrato (
  id_contrato text PRIMARY KEY,
  id_cliente text NOT NULL REFERENCES cliente,
  titulo text NOT NULL,
  version int NOT NULL,
  huella text NOT NULL,
  vigente_desde date NOT NULL,
  vigente_hasta date,
  archivo text NOT NULL,
  paginas int NOT NULL
);
CREATE TABLE clausula (
  id_clausula text PRIMARY KEY,
  id_contrato text NOT NULL REFERENCES contrato ON DELETE CASCADE,
  id_cliente text NOT NULL REFERENCES cliente,
  numero text NOT NULL,
  tema text NOT NULL CHECK (tema IN ('devolucion','garantia','otro')),
  pagina int NOT NULL,
  texto text NOT NULL,
  parametros jsonb NOT NULL DEFAULT '{}'
);

CREATE TABLE documento (
  id_documento text PRIMARY KEY,
  tipo text NOT NULL CHECK (tipo IN ('ficha','politica')),
  titulo text NOT NULL,
  sku text REFERENCES producto,
  audiencia text NOT NULL CHECK (audiencia IN ('agentes','todos'))
);
CREATE TABLE documento_version (
  id_version text PRIMARY KEY,
  id_documento text NOT NULL REFERENCES documento ON DELETE CASCADE,
  version int NOT NULL,
  huella text NOT NULL,
  vigente boolean NOT NULL DEFAULT false,
  archivo_original text NOT NULL,
  archivo_pdf text NOT NULL,
  paginas int NOT NULL,
  procesado_en timestamptz NOT NULL DEFAULT now(),
  proceso jsonb NOT NULL DEFAULT '{}',
  UNIQUE (id_documento, version)
);
CREATE UNIQUE INDEX una_version_vigente ON documento_version (id_documento) WHERE vigente;
CREATE TABLE pagina (
  id_version text REFERENCES documento_version ON DELETE CASCADE,
  numero int NOT NULL,
  imagen text NOT NULL,
  metodo text NOT NULL CHECK (metodo IN ('texto','ocr')),
  confianza real,
  texto text NOT NULL,
  detalle jsonb NOT NULL DEFAULT '{}',
  PRIMARY KEY (id_version, numero)
);
CREATE TABLE fragmento (
  id_fragmento text PRIMARY KEY,
  id_version text NOT NULL REFERENCES documento_version ON DELETE CASCADE,
  id_documento text NOT NULL REFERENCES documento ON DELETE CASCADE,
  pagina int NOT NULL,
  seccion text NOT NULL,
  tema text NOT NULL DEFAULT 'otro',
  texto text NOT NULL,
  parametros jsonb NOT NULL DEFAULT '{}',
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('spanish', sin_tildes(texto))) STORED,
  embedding vector(1024)
);
CREATE INDEX fragmento_tsv ON fragmento USING gin (tsv);
CREATE INDEX fragmento_vec ON fragmento USING hnsw (embedding vector_cosine_ops);

CREATE TABLE conversacion (
  id_conversacion uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  id_actor text NOT NULL REFERENCES actor,
  id_cliente text REFERENCES cliente,
  interlocutor_verificado boolean NOT NULL DEFAULT false,
  creada_en timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE turno (
  id_turno uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  id_conversacion uuid NOT NULL REFERENCES conversacion ON DELETE CASCADE,
  id_actor text NOT NULL REFERENCES actor,
  traza uuid NOT NULL,
  pregunta text NOT NULL,
  respuesta jsonb NOT NULL,
  creado_en timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE borrador_caso (
  id_operacion uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  id_conversacion uuid NOT NULL REFERENCES conversacion ON DELETE CASCADE,
  id_actor text NOT NULL REFERENCES actor,
  id_cliente text NOT NULL REFERENCES cliente,
  traza uuid NOT NULL,
  accion text NOT NULL CHECK (accion IN ('crear','actualizar')),
  contenido jsonb NOT NULL,
  contenido_ia jsonb NOT NULL,
  huella text NOT NULL,
  id_caso text,
  etag_leido text,
  estado text NOT NULL DEFAULT 'propuesto'
    CHECK (estado IN ('propuesto','ejecutando','creado','incierto','fallido','vencido')),
  intentos int NOT NULL DEFAULT 0,
  detalle text,
  creado_en timestamptz NOT NULL DEFAULT now(),
  vence_en timestamptz NOT NULL DEFAULT now() + interval '30 minutes',
  actualizado_en timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE auditoria (
  id_evento bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  momento timestamptz NOT NULL DEFAULT now(),
  traza uuid NOT NULL,
  id_actor text NOT NULL,
  id_cliente text,
  evento text NOT NULL,
  solicitado_por text NOT NULL CHECK (solicitado_por IN ('persona','ia','sistema')),
  ejecutado_por text NOT NULL CHECK (ejecutado_por IN ('persona','ia','sistema')),
  detalle jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX auditoria_traza ON auditoria (traza);
CREATE FUNCTION auditoria_solo_agrega() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN RAISE EXCEPTION 'la auditoría solo admite altas'; END $$;
CREATE TRIGGER auditoria_inmutable BEFORE UPDATE OR DELETE ON auditoria
  FOR EACH ROW EXECUTE FUNCTION auditoria_solo_agrega();

DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['cliente','pedido','cliente_equivalencia','cobertura_contrato','contrato',
    'clausula','documento','documento_version','pagina','fragmento','conversacion','turno',
    'borrador_caso','auditoria'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY ingesta ON %I TO nova_ingesta USING (true) WITH CHECK (true)', t);
  END LOOP;
END $$;

-- Agente: clientes de sus regiones vigentes. Cliente: solo él mismo.
CREATE POLICY app_cliente ON cliente FOR SELECT TO nova_app USING (
  EXISTS (SELECT 1 FROM actor a WHERE a.id_actor = ctx('actor') AND a.activo AND (
    (a.rol = 'cliente' AND a.id_cliente = cliente.id_cliente) OR
    (a.rol = 'agente' AND EXISTS (SELECT 1 FROM actor_region r
       WHERE r.id_actor = a.id_actor AND r.vigente AND r.region = cliente.region)))));

-- Datos de cliente: además debe ser el cliente activo de la conversación.
-- La subconsulta sobre cliente ya pasa por app_cliente.
DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['pedido','cliente_equivalencia','cobertura_contrato','contrato','clausula'] LOOP
    EXECUTE format($p$CREATE POLICY app_%1$s ON %1$I FOR SELECT TO nova_app USING (
      id_cliente = ctx('cliente_activo')
      AND EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = %1$I.id_cliente))$p$, t);
  END LOOP;
END $$;

CREATE POLICY app_documento ON documento FOR SELECT TO nova_app USING (
  EXISTS (SELECT 1 FROM actor a WHERE a.id_actor = ctx('actor') AND a.activo
          AND (a.rol = 'agente' OR audiencia = 'todos')));
CREATE POLICY app_version ON documento_version FOR SELECT TO nova_app USING (
  EXISTS (SELECT 1 FROM documento d WHERE d.id_documento = documento_version.id_documento));
CREATE POLICY app_pagina ON pagina FOR SELECT TO nova_app USING (
  EXISTS (SELECT 1 FROM documento_version v WHERE v.id_version = pagina.id_version));
CREATE POLICY app_fragmento ON fragmento FOR SELECT TO nova_app USING (
  EXISTS (SELECT 1 FROM documento_version v WHERE v.id_version = fragmento.id_version AND v.vigente));

CREATE POLICY app_conversacion ON conversacion TO nova_app
  USING (id_actor = ctx('actor') AND (id_cliente IS NULL OR
         EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = conversacion.id_cliente)))
  WITH CHECK (id_actor = ctx('actor') AND (id_cliente IS NULL OR
         EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = conversacion.id_cliente)));
CREATE POLICY app_turno ON turno TO nova_app
  USING (id_actor = ctx('actor') AND EXISTS (SELECT 1 FROM conversacion k WHERE k.id_conversacion = turno.id_conversacion))
  WITH CHECK (id_actor = ctx('actor') AND EXISTS (SELECT 1 FROM conversacion k WHERE k.id_conversacion = turno.id_conversacion));
CREATE POLICY app_borrador ON borrador_caso TO nova_app
  USING (id_actor = ctx('actor') AND id_cliente = ctx('cliente_activo')
         AND EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = borrador_caso.id_cliente))
  WITH CHECK (id_actor = ctx('actor') AND id_cliente = ctx('cliente_activo')
         AND EXISTS (SELECT 1 FROM cliente c WHERE c.id_cliente = borrador_caso.id_cliente));
CREATE POLICY app_auditoria_alta ON auditoria FOR INSERT TO nova_app WITH CHECK (id_actor = ctx('actor'));
CREATE POLICY app_auditoria_lee ON auditoria FOR SELECT TO nova_app USING (id_actor = ctx('actor'));

GRANT USAGE ON SCHEMA public TO nova_app, nova_ingesta;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO nova_app;
GRANT INSERT ON conversacion, turno, borrador_caso, auditoria TO nova_app;
GRANT UPDATE ON borrador_caso TO nova_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON lote_carga, producto, cliente, pedido, cliente_equivalencia,
  cobertura_contrato, contrato, clausula, documento, documento_version, pagina, fragmento,
  actor, actor_region TO nova_ingesta;
