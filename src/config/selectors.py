class RorSelectors:
    DISTRICT = "#ctl00_ContentPlaceHolder1_ddlDistrict"
    TAHASIL = "#ctl00_ContentPlaceHolder1_ddlTahsil"
    VILLAGE = "#ctl00_ContentPlaceHolder1_ddlVillage"
    KHATIYAN_RADIO = "#ctl00_ContentPlaceHolder1_rbtnRORSearchtype_0"
    KHATIYAN = "#ctl00_ContentPlaceHolder1_ddlBindData"
    VIEW_ROR = "#ctl00_ContentPlaceHolder1_btnRORFront"
    BACK_TO_KHATIYAN = "#btnKhatiyan"

    TENANT = "#gvfront_ctl02_lblName"
    WATER_TAX = "#gvfront_ctl02_lblWaterTax"
    RENT = "#gvfront_ctl02_lblTax"
    CESS = "#gvfront_ctl02_lblSes"
    OTHER_CESS = "#gvfront_ctl02_lblOtherses"
    DESCRIPTION = "#gvfront_ctl02_lblDescription"
    SPECIAL_CASE = "#gvfront_ctl02_lblSpecialCase"
    PUBLICATION_DATE = "#gvfront_ctl02_lblLastPublishDate"
    TAX_DATE = "#gvfront_ctl02_lblTaxDate"

    RESULT_IDENTITY = {
        "district": ("lblDistrictName", "lblDistrict"),
        "tahasil": ("lblTahasilName", "lblTahasil", "lblTahsil"),
        "village": ("lblVillageName", "lblVillage"),
        "khata": ("lblKhatiyanslNo", "lblKhataNo", "lblKhatiyanNo", "lblKhata", "lblKhatiyan"),
    }
    RESULT_LABELS = {
        "district": r"^(?:ଜିଲ୍ଲା|District)\s*[:：]\s*(.+)$",
        "tahasil": r"^(?:ତହସିଲ|Tahasil|Tahsil)\s*[:：]\s*(.+)$",
        "village": r"^(?:ମୌଜା|Village|Mouza)\s*[:：]\s*(.+)$",
    }

