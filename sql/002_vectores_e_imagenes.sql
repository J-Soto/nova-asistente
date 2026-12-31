-- Con qué modelo se calculó cada vector. Vectores de modelos distintos no se pueden comparar.
ALTER TABLE fragmento ADD COLUMN embedding_modelo text;

UPDATE pagina SET imagen = regexp_replace(imagen, '^.*[\\/]', '');
