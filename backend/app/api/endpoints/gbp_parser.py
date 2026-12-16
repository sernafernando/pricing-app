"""
Endpoint para parsear respuestas SOAP del ERP (reemplazo del worker de Cloudflare)
"""

from fastapi import APIRouter, HTTPException, Request, Depends
from typing import Any
import httpx
import re
import json
from xml.sax.saxutils import escape as xml_escape
from app.api.deps import get_user_or_localhost, get_current_user
from app.core.config import settings

router = APIRouter()

# Configuración del ERP desde Settings (validadas por Pydantic)
P_USERNAME = settings.GBP_USERNAME
P_PASSWORD = settings.GBP_PASSWORD
P_COMPANY = settings.GBP_COMPANY
P_WEBWS = settings.GBP_WEBWS
SOAP_URL = "http://ws.globalbluepoint.com/pastoriza/app_webservices/wsBasicQuery.asmx"

# Cache en memoria para el token (simple, sin Redis)
_token_cache = {"token": None}

# Timeouts por script (segundos). Scripts pesados que superan el default de 300s.
SCRIPT_TIMEOUTS: dict[str, float] = {
    "scriptAgeing": 600.0,  # catálogo completo ~14k filas, tarda ~360s
}

# The only GBP scripts this endpoint runs, with the parameters each one takes. Any other strScriptLabel is a 400 and
# never reaches GBP (cargador-clientes S5: closed before Pricing's first GBP write).
SCRIPT_CONFIG = {
    "scriptDashboard": ["fromDate", "toDate"],
    "scriptVentasFuera2": ["fromDate", "toDate"],
    "OtroScript": ["item_id"],
    "scriptVentasML": ["fromDate", "toDate", "itemID"],
    "serialToSheets": ["itemSerial"],
    "mlidToSheets": ["mlID"],
    "scriptAgeing": ["fromDate", "toDate"],
    "scriptMLTitle": ["item_id"],
    "scriptTpLink": ["fromDate", "toDate"],
    "scriptCommercial": ["fromDate", "toDate", "ctTransaction", "fromCtTransaction", "toCtTransaction"],
    "scriptItemTransaction": ["fromDate", "toDate", "itTransaction"],
    "scriptItemTransactionDetails": ["fromItTransaction", "fromItTransaction"],
    "scriptMLOrdersHeader": ["fromDate", "toDate", "mloId"],
    "scriptMLOrdersDetail": ["fromDate", "toDate", "mlodId"],
    "scriptMLOrdersShipping": ["fromDate", "toDate", "mlmId", "mloId", "MLshippingID"],
    "scriptMLItemsPublicados": [
        "fromDate",
        "toDate",
        "mlpId",
        "mlpIdFrom",
        "mlpIdTo",
        "itemID",
        "mlaID",
        "updateFrom",
        "updateTo",
    ],
    "scriptItemCostListHistory": ["fromDate", "toDate", "iclhID"],
    "scriptItemCostList": ["fromDate", "toDate", "coslisID"],
    "scriptCurExchHistory": ["fromDate", "toDate", "cehID"],
    "scriptSaleOrderHeader": ["fromDate", "toDate", "sohID", "braID", "updateFromDate", "updateToDate"],
    "scriptSaleOrderDetail": [
        "fromDate",
        "toDate",
        "sohID",
        "sohID2",
        "sodID",
        "braID",
        "updateFromDate",
        "updateToDate",
    ],
    "scriptSaleOrderHeaderHistory": [
        "fromDate",
        "toDate",
        "sohID",
        "sohhID",
        "braID",
        "updateFromDate",
        "updateToDate",
    ],
    "scriptSaleOrderDetailHistory": ["fromDate", "toDate", "sohID", "sohhID", "sodID", "braID"],
    "scriptPurchaseOrderHeader": ["fromDate", "toDate", "pohID", "braID", "updateFromDate", "updateToDate"],
    "scriptPurchaseOrderDetail": ["fromDate", "toDate", "pohID", "pohID2", "podID", "braID"],
    "scriptVentasFueraOM": ["fromDate", "toDate", "braID"],
    "scriptBrand": ["brandID"],
    "scriptCategory": ["catID"],
    "scriptSubCategory": ["catID", "subCatID"],
    "scriptItem": ["brandID", "catID", "subCatID", "itemID", "itemCode", "lastUpdate", "lastUpdateByProcess"],
    "scriptTaxName": ["taxID"],
    "scriptItemTaxes": ["taxID", "itemID"],
    "scriptSupplier": ["suppID", "cuit"],
    "scriptItemSerials": [
        "fromDate",
        "toDate",
        "isID",
        "isIDfrom",
        "isIDto",
        "itemID",
        "isSerial",
        "ctTransaction",
        "itTransaction",
    ],
    "scriptCustomer": ["custID", "fromCustID", "toCustID", "lastUpdate"],
    "scriptBranch": ["braID", "frombraID", "tobraID"],
    "scriptSalesman": ["smID", "fromSmID", "toSmID"],
    "scriptDocumentFile": ["dfID", "braID"],
    "scriptFiscalClass": ["fcID"],
    "scriptTaxNumberType": ["tntID"],
    "scriptState": ["countryID", "stateID"],
    "scriptItemAssociation": ["itemAID", "itemAID4update", "itemID", "item1ID"],
    "scriptPriceListItems": [
        "priceListID",
        "itemID",
        "itemIDfrom",
        "itemIDto",
        "compID",
        "updateFromDate",
        "updateToDate",
    ],
    "scriptItemStorage": ["storID", "itemID", "itemIDfrom", "itemIDto", "compID", "updateFromDate", "updateToDate"],
    "scriptTiendaNubeOrders": ["fromDate", "toDate", "tnoID", "tnoIDfrom", "tnoIDto"],
    # GBP's TN links per variant (tbTiendaNube_ItemsRelations), JSON format; read-only (tn-vinculaciones S1).
    "scriptTiendaNubeItems": ["itemID"],
    "scriptEnvios": ["fromDate", "toDate"],
    "scriptSaleOrderTimes": ["fromDate", "toDate", "sohID", "braID", "sotID"],
    "scriptMLUsersData": ["fromDate", "toDate", "mlUserID", "nickname", "idFrom", "idTo"],
    "scriptItemTransactionSerials": [
        "itsID",
        "itsIDfrom",
        "itsIDto",
        "isID",
        "itTransaction",
        "ctTransaction",
    ],
    "scriptSaleOrderSerials": ["soseID", "soseIDfrom", "soseIDto", "sohID", "isID"],
    "scriptStorage": ["storID"],
    "scriptRMAHeader": ["rmahID", "fromDate", "toDate"],
    "scriptRMADetail": ["rmadID", "rmahID", "fromDate", "toDate"],
    "scriptRMAAddItems": ["rmaaiID", "rmahID", "rmadID"],
    "scriptRMADetailAttribHistory": ["rmadhID", "rmahID", "rmadID"],
    "scriptRMASupplierCreditNotePending": ["rmancID", "rmahID", "rmadID"],
}

# Operations that run a GBP script. They go ONLY through the allow-listed strScriptLabel branch, never via opName
# (verify #2715: opName let any script run, bypassing SCRIPT_CONFIG).
OPERACIONES_DE_SCRIPT = frozenset({"wsGBPScriptExecute4Dataset"})

# Configuración de operaciones
OPERATION_CONFIG = {
    "ItemStorage_funGetXMLData": {
        "soapAction": "http://microsoft.com/webservices/ItemStorage_funGetXMLData",
        "params": ["intStor_id", "intItem_id"],
        "template": """<ItemStorage_funGetXMLData xmlns="http://microsoft.com/webservices/">
            <intStor_id>{intStor_id}</intStor_id>
            <intItem_id>{intItem_id}</intItem_id>
        </ItemStorage_funGetXMLData>""",
    },
    "wsExportDataById": {
        "soapAction": "http://microsoft.com/webservices/wsExportDataById",
        "params": ["intExpgr_id"],
        "template": """<wsExportDataById xmlns="http://microsoft.com/webservices/">
            <intExpgr_id>{intExpgr_id}</intExpgr_id>
        </wsExportDataById>""",
    },
    "wsGBPScriptExecute4Dataset": {
        "soapAction": "http://microsoft.com/webservices/wsGBPScriptExecute4Dataset",
        "params": ["strScriptLabel", "strJSonParameters"],
        "template": """<wsGBPScriptExecute4Dataset xmlns="http://microsoft.com/webservices/">
            <strScriptLabel>{strScriptLabel}</strScriptLabel>
            <strJSonParameters>{strJSonParameters}</strJSonParameters>
        </wsGBPScriptExecute4Dataset>""",
    },
    "wsItem_funGetXMLDataById": {
        "soapAction": "http://microsoft.com/webservices/wsItem_funGetXMLDataById",
        "params": ["intItemID"],
        "template": """<wsItem_funGetXMLDataById xmlns="http://microsoft.com/webservices/">
            <intItemID>{intItemID}</intItemID>
        </wsItem_funGetXMLDataById>""",
    },
    "ws_GetItemAssociationOrComposition": {
        "soapAction": "http://microsoft.com/webservices/ws_GetItemAssociationOrComposition",
        "params": ["intItemID", "bolIsAssociation"],
        "template": """<ws_GetItemAssociationOrComposition xmlns="http://microsoft.com/webservices/">
            <intItemID>{intItemID}</intItemID>
            <bolIsAssociation>{bolIsAssociation}</bolIsAssociation>
        </ws_GetItemAssociationOrComposition>""",
    },
    "PriceListItems_funGetXMLData": {
        "soapAction": "http://microsoft.com/webservices/PriceListItems_funGetXMLData",
        "params": ["pPriceList", "pItem"],
        "template": """<PriceListItems_funGetXMLData xmlns="http://microsoft.com/webservices/">
            <pPriceList>{pPriceList}</pPriceList>
            <pItem>{pItem}</pItem>
        </PriceListItems_funGetXMLData>""",
    },
    "ItemBasicData_funGetXMLData": {
        "soapAction": "http://microsoft.com/webservices/ItemBasicData_funGetXMLData",
        "params": ["bitOnlyNewOrUpdated"],
        "template": """<ItemBasicData_funGetXMLData xmlns="http://microsoft.com/webservices/">
            <bitOnlyNewOrUpdated>{bitOnlyNewOrUpdated}</bitOnlyNewOrUpdated>
        </ItemBasicData_funGetXMLData>""",
    },
    "Item_funGetXMLData": {
        "soapAction": "http://microsoft.com/webservices/Item_funGetXMLData",
        "params": [],
        "template": """<Item_funGetXMLData xmlns="http://microsoft.com/webservices/" />""",
    },
    "ws_GetLatestItemsUpdated": {
        "soapAction": "http://microsoft.com/webservices/ws_GetLatestItemsUpdated",
        "params": ["intLastUpdateID"],
        "template": """<ws_GetLatestItemsUpdated xmlns="http://microsoft.com/webservices/">
            <intLastUpdateID>{intLastUpdateID}</intLastUpdateID>
        </ws_GetLatestItemsUpdated>""",
    },
    "Category_funGetXMLData": {
        "soapAction": "http://microsoft.com/webservices/Category_funGetXMLData",
        "params": [],
        "template": """<Category_funGetXMLData xmlns="http://microsoft.com/webservices/" />""",
    },
    "SubCategory_funGetXMLData": {
        "soapAction": "http://microsoft.com/webservices/SubCategory_funGetXMLData",
        "params": ["pCategory"],
        "template": """<SubCategory_funGetXMLData xmlns="http://microsoft.com/webservices/">
            <pCategory>{pCategory}</pCategory>
        </SubCategory_funGetXMLData>""",
    },
}


async def authenticate_user() -> str:
    """Autentica con el ERP y retorna el token"""
    soap_action = "http://microsoft.com/webservices/AuthenticateUser"
    xml_payload = f"""<?xml version="1.0" encoding="utf-8"?>
    <soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
                   xmlns:xsd="http://www.w3.org/2001/XMLSchema"
                   xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
      <soap:Header>
        <wsBasicQueryHeader xmlns="http://microsoft.com/webservices/">
          <pUsername>{P_USERNAME}</pUsername>
          <pPassword>{P_PASSWORD}</pPassword>
          <pCompany>{P_COMPANY}</pCompany>
          <pBranch>1</pBranch>
          <pLanguage>2</pLanguage>
          <pWebWervice>{P_WEBWS}</pWebWervice>
        </wsBasicQueryHeader>
      </soap:Header>
      <soap:Body>
        <AuthenticateUser xmlns="http://microsoft.com/webservices/" />
      </soap:Body>
    </soap:Envelope>"""

    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            SOAP_URL,
            content=xml_payload,
            headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": soap_action},
        )

    match = re.search(r"<AuthenticateUserResult>(.*?)</AuthenticateUserResult>", response.text)
    if not match:
        raise HTTPException(status_code=500, detail="No se pudo obtener token del ERP")

    token = match.group(1)
    _token_cache["token"] = token
    return token


async def call_soap_service(soap_body: str, soap_action: str, token: str, timeout: float = 300.0) -> str:
    """Llama al servicio SOAP del ERP.

    Args:
        soap_body: Cuerpo XML del mensaje SOAP (sin el envelope).
        soap_action: Valor del header SOAPAction.
        token: Token de autenticación del ERP.
        timeout: Timeout en segundos para la llamada HTTP (default 300s).
                 Scripts pesados como scriptAgeing necesitan valores mayores.
    """
    xml_payload = f"""<?xml version="1.0" encoding="utf-8"?>
    <soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
                   xmlns:xsd="http://www.w3.org/2001/XMLSchema"
                   xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
      <soap:Header>
        <wsBasicQueryHeader xmlns="http://microsoft.com/webservices/">
          <pUsername>{P_USERNAME}</pUsername>
          <pPassword>{P_PASSWORD}</pPassword>
          <pCompany>{P_COMPANY}</pCompany>
          <pWebWervice>{P_WEBWS}</pWebWervice>
          <pAuthenticatedToken>{token}</pAuthenticatedToken>
        </wsBasicQueryHeader>
      </soap:Header>
      <soap:Body>
        {soap_body}
      </soap:Body>
    </soap:Envelope>"""

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            SOAP_URL,
            content=xml_payload,
            headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": soap_action},
        )

    return response.text


def parse_soap_response(xml_content: str) -> Any:
    """Parsea la respuesta SOAP y extrae los datos"""
    # Buscar el tag Result
    match = re.search(r"<\w*:?\s*\w+Result[^>]*>([\s\S]*?)</\w*:?\s*\w+Result>", xml_content)
    if not match:
        return [{"error": "No se encontró el tag result"}]

    # Decodificar entidades HTML
    inner_xml = match.group(1)
    inner_xml = inner_xml.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    inner_xml = inner_xml.replace("&quot;", '"').replace("&apos;", "'")

    # Remover CDATA
    inner_xml = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", inner_xml, flags=re.DOTALL)

    # Buscar tablas
    tables = re.findall(r"<Table[\s\S]*?</Table>", inner_xml)

    if tables:
        rows = []
        for table_xml in tables:
            row = {}
            # Extraer tags
            tag_matches = re.findall(r"<([^>/\s]+)>([^<]*)</\1>", table_xml)
            for tag_name, tag_value in tag_matches:
                value = tag_value.strip()

                # Intentar parsear JSON
                if value and len(value) > 1:
                    first, last = value[0], value[-1]
                    if (first == "{" and last == "}") or (first == "[" and last == "]"):
                        try:
                            value = json.loads(value)
                        except (json.JSONDecodeError, ValueError):
                            pass

                row[tag_name] = value

            rows.append(row)

        # Si es una sola fila con un solo campo que es un array, retornar el array
        if len(rows) == 1 and len(rows[0]) == 1:
            value = list(rows[0].values())[0]
            if isinstance(value, list):
                return value

        return rows
    else:
        # Buscar JSON directo
        json_match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", inner_xml)
        if json_match:
            try:
                return json.loads(json_match.group(1))
            except (json.JSONDecodeError, ValueError):
                return [{"raw": inner_xml}]
        else:
            return [{"raw": inner_xml}]


@router.get("/gbp-parser", operation_id="gbp_parser_get")
@router.post("/gbp-parser", operation_id="gbp_parser_post")
async def gbp_parser(request: Request, _user=Depends(get_user_or_localhost)):
    """
    Endpoint para parsear respuestas SOAP del ERP.
    Reemplaza el worker de Cloudflare.

    Soporta tanto GET (query params) como POST (body JSON)
    """
    try:
        # Obtener parámetros (GET o POST)
        if request.method == "GET":
            body = dict(request.query_params)
            # Convertir números
            for k, v in body.items():
                if v.strip():
                    try:
                        num_val = float(v)
                        if num_val.is_integer():
                            body[k] = int(num_val)
                        else:
                            body[k] = num_val
                    except (ValueError, AttributeError):
                        pass
        else:
            body = await request.json()

        if not body:
            raise HTTPException(status_code=400, detail="No se enviaron parámetros")

        intExpgr_id = body.get("intExpgr_id")
        strScriptLabel = body.get("strScriptLabel")
        opName = body.get("opName")

        soap_body = ""
        soap_action = None
        soap_timeout: float = 300.0

        # Construir SOAP body según tipo de operación
        if intExpgr_id:
            conf = OPERATION_CONFIG["wsExportDataById"]
            soap_action = conf["soapAction"]
            soap_body = conf["template"].format(intExpgr_id=xml_escape(str(intExpgr_id)))

        elif strScriptLabel:
            allowed_params = SCRIPT_CONFIG.get(strScriptLabel)
            if allowed_params is None:
                raise HTTPException(status_code=400, detail="Script no permitido")
            params = {k: body[k] for k in allowed_params if k in body}
            # XML text: a value can't close the tag and add SOAP elements of its own.
            json_params = xml_escape(json.dumps(params))

            conf = OPERATION_CONFIG["wsGBPScriptExecute4Dataset"]
            soap_action = conf["soapAction"]
            soap_body = conf["template"].format(strScriptLabel=strScriptLabel, strJSonParameters=json_params)
            soap_timeout = SCRIPT_TIMEOUTS.get(strScriptLabel, 300.0)

        elif opName:
            if opName in OPERACIONES_DE_SCRIPT:
                raise HTTPException(
                    status_code=400, detail="Operación no permitida: los scripts van por strScriptLabel"
                )
            conf = OPERATION_CONFIG.get(opName)
            if not conf:
                raise HTTPException(status_code=400, detail=f"Operación desconocida: {opName}")

            # Construir parámetros (XML text: a value can't add SOAP elements of its own)
            params = {}
            for param in conf["params"]:
                if param in body:
                    params[param] = xml_escape(str(body[param]))
                else:
                    params[param] = -1

            soap_action = conf["soapAction"]
            soap_body = conf["template"].format(**params)

        else:
            raise HTTPException(
                status_code=400, detail="Faltan parámetros válidos (intExpgr_id, strScriptLabel o opName)"
            )

        # Obtener o crear token
        token = _token_cache.get("token")
        if not token:
            token = await authenticate_user()

        # Llamar al SOAP
        xml_content = await call_soap_service(soap_body, soap_action, token, timeout=soap_timeout)

        # Si el token expiró, renovar y reintentar
        if "TOKEN Expired" in xml_content:
            token = await authenticate_user()
            xml_content = await call_soap_service(soap_body, soap_action, token, timeout=soap_timeout)

        # Parsear respuesta
        data = parse_soap_response(xml_content)

        return data

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/gbp-parser/health")
def health_check(current_user=Depends(get_current_user)):
    """Health check del parser. Requires authentication."""
    return {"status": "ok", "service": "gbp-parser"}
