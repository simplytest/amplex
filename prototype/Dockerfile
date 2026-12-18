FROM python:3.13-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

# Protokoll-Kern + Host/Treiber + DX-Schicht und Fach-Services – stdlib-only.
COPY syncpoint ./syncpoint
COPY txidl ./txidl
COPY idl ./idl
COPY node_main.py ctl.py txruntime.py service_main.py services.py app.py ./

# Client-Stubs aus den `.txidl`-Contracts generieren – app.py importiert sie
# (Package `gen`). Contract-First: die IDL ist die einzige Quelle der Wahrheit.
RUN python -m txidl gen --kind client --package --out gen \
        idl/inventory.txidl idl/billing.txidl idl/shipping.txidl

EXPOSE 8080
CMD ["python", "node_main.py"]
