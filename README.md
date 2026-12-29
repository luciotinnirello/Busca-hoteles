# Busca hoteles

Compara precios de hoteles all inclusive en el Caribe y publica una página para verlos.

**Página:** https://luciotinnirello.github.io/Busca-hoteles/

## Puesta en marcha

1. Settings → Secrets and variables → Actions → New repository secret: `SERPAPI_KEY`, con la clave de serpapi.com.
2. Settings → Pages → Source: **GitHub Actions**. Con el plan gratis de GitHub, el repo tiene que ser público.
3. Actions → Actualizar hoteles → Run workflow.

## Cambiar el viaje

Editá `config.json`: noches, adultos, edades de los menores (por ejemplo `[5, 9]`), fechas y destinos.
`noches` es una lista: `[7, 10]` compara las dos estadías. Si cambian los pasajeros, los precios guardados se borran y se buscan de nuevo.

## Cupo

Corre cada 6 horas. Cada búsqueda cubre un destino, una fecha y una cantidad de noches. El script lee cuántas quedan en
SerpApi y las reparte hasta la renovación, empezando por los precios más viejos. La primera corrida
y la opción "Renovar todos los precios" las buscan todas, hasta 48 por corrida (el plan gratis permite 50 por hora).
