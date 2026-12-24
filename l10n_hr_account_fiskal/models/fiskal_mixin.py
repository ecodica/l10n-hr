import base64
import io
import logging
from datetime import datetime
import pytz

import qrcode

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare
from odoo.addons.l10n_hr_base.models.res_company import FISKAL_DATETIME_FORMAT, RACUN_DATETIME_FORMAT


from ..fiskal import fiskal

_logger = logging.getLogger(__name__)

# Format of the "datv" parameter of the receipt verification URL
QR_DATETIME_FORMAT = "%Y%m%d_%H%M"

# Timezone used to reconstruct the fiscal datetime of an invoice that was
# fiscalized before the value was stored on the move - the same assumption the
# 17.0.1.1.2 migration makes. Every fiscal message this module ever built from a
# correctly configured Croatian database used local time.
FISKAL_LEGACY_TZ = "Europe/Zagreb"


class FiscalFiscalMixin(models.AbstractModel):
    """
    Basic fields and methods for all fiscal classes
    - inherit for invoice, sale, procurment etc...
    """

    _name = "l10n.hr.fiskal.mixin"
    _description = "Croatia Fiscalisation base mixin"

    def generate_fiskal_url(self):
        """ Generate URL for fiscalisation """
        self.ensure_one()
        if not self.l10n_hr_fiskal_dat_vrijeme:
            # The datetime FINA holds is unknown, so the receipt cannot be looked
            # up. An empty URL means "no QR code"; a URL built from a re-rendered
            # datetime would be a QR that does not resolve.
            return ""
        url = "https://porezna.gov.hr/rn?"
        if self.l10n_hr_jir:
            url += "jir=" + self.l10n_hr_jir  # fiskalizirani racun
        else:
            # ispis prije poslane fiskalne poruke ili je poslana poruka
            # imala neku gresku pa JIR nije dodjeljen
            url += "zki=" + self.l10n_hr_zki
        url += "&datv=" + self._l10n_hr_fiskal_qr_datetime()
        # bez decimalne tocke u linku!
        url += "&izn=" + self._l10n_hr_fiskal_iznos_ukupno().replace(".", "")
        return url

    def _generate_fiskal_qr_code(self):
        self.ensure_one()
        url = self.generate_fiskal_url()
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=10,
            border=1,
        )
        qr.add_data(url)
        qr.make(fit=True)
        try:
            img = qr.make_image(fill_color="black", back_color="white")
            ret = io.BytesIO()
            img.save(ret, img.kind)
            ret.seek(0)
            res = base64.b64encode(ret.getvalue())
        except Exception as e:
            _logger.error(repr(e))
            res = False
        return res

    @api.depends(
        "l10n_hr_jir",
        "l10n_hr_zki",
        "l10n_hr_fiskal_dat_vrijeme",
        "amount_total_signed",
    )
    def _compute_l10n_hr_fiskal_qr(self):
        for inv in self:
            if (
                (not inv.l10n_hr_jir and not inv.l10n_hr_zki)
                or not inv.l10n_hr_fiskal_dat_vrijeme
            ):
                # No QR at all rather than one whose datetime was not the one
                # registered with FINA.
                inv.l10n_hr_fiskal_qr = False
                continue
            inv.l10n_hr_fiskal_qr = inv._generate_fiskal_qr_code()

    l10n_hr_zki = fields.Char(string="ZKI", readonly=True, copy=False)
    l10n_hr_jir = fields.Char(string="JIR", readonly=True, copy=False)
    l10n_hr_fiskal_dat_vrijeme = fields.Char(
        string="Fiskal DatVrijeme",
        size=19,
        readonly=True,
        copy=False,
        help="Invoice date and time exactly as signed into the ZKI and sent to "
        "FINA as Racun/DatVrijeme (dd.mm.yyyyThh:mm:ss). Frozen at "
        "fiscalisation; the verification QR code is built from it.",
    )
    # l10n_hr_vrijeme_xml = fields.Char(  # probably not needed but heck...
    #     string="XML time",
    #     help="Value for fiscalization msg stored as string",
    #     size=19,
    #     readonly=True,
    #     copy=False,
    # )
    l10n_hr_paragon_br = fields.Char(
        "Paragon nr.",
        readonly=True,
        copy=False,
        # states={"draft": [("readonly", False)]}, ## States are no longer used in odoo 17  - logc is handeled in the view
        # TODO translateME!
        help="If system was down, and invoice is records on 'paragon blok',"
        ". This needs to be entered BEFORE confirming the invoice.",
    )
    l10n_hr_late_delivery = fields.Boolean(
        string="Late delivery",
        readonly=True,
        copy=False,
        # states={"draft": [("readonly", False)]}, ## States are no longer used in odoo 17  - logc is handeled in the view
        help="Checked if message could not be sent at time of invoicing",
    )
    l10n_hr_fiskal_qr = fields.Binary(
        compute="_compute_l10n_hr_fiskal_qr",
        help="Binary field visible in the interface",
    )

    def _l10n_hr_fiskal_message_tz(self):
        """Timezone the fiscal timestamps of a new message are rendered in."""
        return self.env.context.get("tz") or self.env.user.tz or "UTC"

    def _l10n_hr_fiskal_local_datetime(self, tz_name):
        """``l10n_hr_vrijeme_izdavanja`` (naive UTC) rendered in ``tz_name``."""
        self.ensure_one()
        return self.l10n_hr_vrijeme_izdavanja.replace(tzinfo=pytz.utc).astimezone(
            pytz.timezone(tz_name)
        )

    def _l10n_hr_fiskal_freeze_dat_vrijeme(self):
        """Freeze the datetime that identifies this invoice towards FINA.

        ``Racun/DatVrijeme`` is signed into the ZKI, sent to FINA and printed
        inside the verification QR code, so all three consumers have to read one
        and the same string. It cannot be re-rendered on demand: the result
        depends on the timezone of whoever reads it, and that is not the user who
        fiscalised the invoice. Rendering it per read is what put every printed
        QR code 1-2 hours off the registered record.
        """
        self.ensure_one()
        if not self.l10n_hr_vrijeme_izdavanja:
            raise ValidationError(
                _("Time of invoicing is not set on %s, it cannot be fiscalized.")
                % self.display_name
            )
        if self.l10n_hr_zki and self.l10n_hr_fiskal_dat_vrijeme:
            return
        if self.l10n_hr_zki:
            # Signed by a version that did not store the value. Reconstruct in
            # Croatian local time - the only timezone this module ever built a
            # fiscal message in - and store the result so it stops being a guess
            # remade on every read.
            tz_name = FISKAL_LEGACY_TZ
        else:
            tz_name = self._l10n_hr_fiskal_message_tz()
        self.l10n_hr_fiskal_dat_vrijeme = self._l10n_hr_fiskal_local_datetime(
            tz_name
        ).strftime(FISKAL_DATETIME_FORMAT)

    def _l10n_hr_fiskal_iznos_ukupno(self):
        """``Racun/IznosUkupno`` - the invoice total as FINA receives it.

        ``amount_total_signed`` is the total in company currency and signed
        (negative for a credit note): identical to the sum of the payment term
        line balances this used to be derived from, but also defined when the
        move happens to carry no payment term line, and - unlike the plain
        ``amount_total`` the QR code used to be built from - the very value that
        goes into the message and into the ZKI.
        """
        self.ensure_one()
        return fiskal.format_decimal(self.amount_total_signed)

    def _l10n_hr_fiskal_racun_datetime(self):
        """The fiscal datetime in the form printed on the invoice/receipt.

        Also the ZKI's second element: the same instant as ``Racun/DatVrijeme``,
        rendered without seconds, which is what this module has always signed.
        """
        self.ensure_one()
        if not self.l10n_hr_fiskal_dat_vrijeme:
            return ""
        return datetime.strptime(
            self.l10n_hr_fiskal_dat_vrijeme, FISKAL_DATETIME_FORMAT
        ).strftime(RACUN_DATETIME_FORMAT)

    def _l10n_hr_fiskal_qr_datetime(self):
        """The ``datv`` parameter of the FINA verification URL."""
        self.ensure_one()
        if not self.l10n_hr_fiskal_dat_vrijeme:
            return ""
        return datetime.strptime(
            self.l10n_hr_fiskal_dat_vrijeme, FISKAL_DATETIME_FORMAT
        ).strftime(QR_DATETIME_FORMAT)

    def _l10n_hr_post_fiskal_check(self):
        res = []
        if (
            self.l10n_hr_fiskal_uredjaj_id.fiskalisation_active
            and not self.company_id.partner_id.company_registry
        ):
            res.append(
                _("Company OIB is not not entered! It is required for fiscalisation")
            )
        if (
            self.l10n_hr_fiskal_uredjaj_id.fiskalisation_active and
            self.partner_id.is_company and
            not self.partner_id.company_registry
        ):
            res.append(
                _("To fiscalize an R1 invoice, an OIB must be set on the company %s") % self.partner_id.display_name
            )
        if (
            self.l10n_hr_fiskal_uredjaj_id.fiskalisation_active and
            self.partner_id.is_company and
            self.l10n_hr_account_payment_type_id.code == 'T'
        ):
            res.append(
                _("R1 invoice cannot be fiscalized with %s payment type") % self.l10n_hr_account_payment_type_id.display_name
            )
        if (
            self.l10n_hr_fiskal_uredjaj_id.fiskalisation_active and
            self.l10n_hr_account_payment_type_id.code == 'G' and
            float_compare(self.amount_total, 10000, precision_digits=self.currency_id.decimal_places) == 1
        ):
            res.append(
                _("Invoice total amount bigger than 10.000,00 € cannot be fiscalized with the %s payment type") %
                self.l10n_hr_account_payment_type_id.display_name
            )
        if (
            self.l10n_hr_fiskal_uredjaj_id.fiskalisation_active and
            self.l10n_hr_account_payment_type_id.code == 'G' and
            self.partner_id.is_company and
            float_compare(self.amount_total, 700, precision_digits=self.currency_id.decimal_places) == 1
        ):
            res.append(
                _("R1 invoice total amount bigger than 700,00 € cannot be fiscalized with the %s payment type") %
                self.l10n_hr_account_payment_type_id.display_name
            )
        if (
            self.l10n_hr_fiskal_uredjaj_id.fiskalisation_active
            and not self.l10n_hr_fiskal_user_id.company_registry
        ):
            res.append(
                _("User OIB is not not entered! It is required for fiscalisation")
            )
        if (not self.company_id.l10n_hr_fiskal_cert_id):
            res.append(
                _(
                    "No fiscal certificate found, please install one "
                    "activate and select it on company setup!"
                )
            )

        # NOTE: if invoice is refunded, then force sam payment type on created credit note
        if (
            self.move_type == 'out_refund' and
            self.reversed_entry_id and
            self.l10n_hr_account_payment_type_id != self.reversed_entry_id.l10n_hr_account_payment_type_id
        ):
            res.append(
                _("Croatia Payment Means on origin invoice %s is different from the Croatia Payment Means on this "
                  "invoice. Please change Croatia Payment Means to the %s"
                ) % (self.reversed_entry_id.name, self.l10n_hr_account_payment_type_id.name)
            )
        # NOTE: if invoice is refunded, then force same l10n_hr_fiskal_uredjaj_id on the created credit note
        if (
            self.move_type == 'out_refund' and
            self.reversed_entry_id and
            self.l10n_hr_fiskal_uredjaj_id != self.reversed_entry_id.l10n_hr_fiskal_uredjaj_id
        ):
            res.append(
                _("Fiskal Device on origin invoice %s is different from the Fiskal Device on this "
                  "invoice. Please change Fiskal Device to the %s"
                ) % (self.reversed_entry_id.name, self.reversed_entry_id.l10n_hr_fiskal_uredjaj_id.name)
            )

        return res

    def _l10n_hr_fiscalization_needed(self, message_type):
        """"Check if invoice should be fiscalized"""
        l10n_hr_account_payment_type_T = self.env.ref('l10n_hr_account_base.l10n_hr_account_payment_type_T', raise_if_not_found=True)
        if self.l10n_hr_fiskal_uredjaj_id.fiskalisation_active and (
            not self.company_id.l10n_hr_fiskal_transaction_type_skip or
            self.l10n_hr_account_payment_type_id.code != l10n_hr_account_payment_type_T.code
        ):
            return True
        return False

    def _get_fisk_tax_values(self):
        tax_data = {
            "Pdv": {},
            "Pnp": {},
            "OstaliPor": [],
            "Naknade": [],
        }
        iznos_oslob_pdv, iznos_ne_podl_opor, iznos_marza = 0.00, 0.00, 0.00

        tax_lines = self.line_ids.filtered(lambda l: l.display_type == 'tax')
        taxative = self.company_id.l10n_hr_fiskal_taxative
        if not taxative:
            # NOTE: tvrtka izvan sustava PDV-a i dalje moze biti obveznik poreza na potrosnju
            tax_lines = tax_lines.filtered(lambda l: l.tax_line_id.l10n_hr_fiskal_type == 'Pnp')

        pnp_repartition = {}
        for tax_line in tax_lines:
            if not tax_line.tax_line_id.l10n_hr_fiskal_type:
                raise ValidationError(_("Tax '%s' missing fiskal type!") % tax_line.tax_line_id.name)
            fiskal_type = tax_line.tax_line_id.l10n_hr_fiskal_type
            stopa = tax_line.tax_line_id.amount
            # NOTE: osnovica and iznos should be on credit side so balance will be negative
            osnovica = tax_line.tax_base_amount
            iznos = tax_line.balance * (-1)
            # if the move is a refund, reverse the osnovica
            if self.move_type in ['in_refund', 'out_refund']:
                osnovica = osnovica * (-1)

            if fiskal_type in ['Pdv', 'Pnp']:
                if not tax_data[fiskal_type].get(stopa):
                    tax_data[fiskal_type][stopa] = {'Osnovica': osnovica, 'Iznos': 0.0}
                elif fiskal_type == 'Pnp' and pnp_repartition.get(
                    tax_line.tax_line_id, tax_line.tax_repartition_line_id
                ) == tax_line.tax_repartition_line_id:
                    # NOTE: zbroji osnovice PNP-a iste stope, ali osnovicu istog poreza
                    # podijeljenog na vise stavki (repartition) uzmi samo jednom
                    tax_data[fiskal_type][stopa]['Osnovica'] += osnovica
                if fiskal_type == 'Pnp':
                    pnp_repartition.setdefault(tax_line.tax_line_id, tax_line.tax_repartition_line_id)
                tax_data[fiskal_type][stopa]['Iznos'] += iznos
            elif fiskal_type == "OstaliPor":
                tax_data["OstaliPor"].append({
                    "Naziv": tax_line.tax_line_id.name,
                    "Stopa": stopa,
                    "Osnovica": osnovica,
                    "Iznos": iznos,
                })

            elif fiskal_type == "Naknade":
                tax_data["Naknade"].append({"NazivN": tax_line.tax_line_id.name, "IznosN": iznos})

        if not taxative:
            return tax_data

        # NOTE: Stavke oslobodjene od poreza, Odoo ne kreira stavke temeljnice ako je stop 0.0
        # TODO: provjeriti kako slati stavke sa stopom 0 i da li ima takvih slucajeva u praksi
        for line in self.line_ids.filtered(
            lambda line: line.display_type == "product"
        ):
            for tax in line.tax_ids:
                if not tax.l10n_hr_fiskal_type:
                    raise ValidationError(_("Tax '%s' missing fiskal type!") % tax.name)
                fiskal_type = tax.l10n_hr_fiskal_type
                osnovica = line.balance * (-1) # TODO verify if this logic is valid to get invoice and refund amounts
                if fiskal_type not in ['oslobodenje', 'ne_podlijeze', 'marza']:
                    continue
                if fiskal_type == "oslobodenje":
                    iznos_oslob_pdv += osnovica
                elif fiskal_type == "ne_podlijeze":
                    iznos_ne_podl_opor += osnovica
                elif fiskal_type == "marza":
                    iznos_marza += osnovica

        # TODO: ovi porezi se ne salju, potrebno ih je ukljuciti ako ih ima
        if iznos_oslob_pdv:
            tax_data["IznosOslobPdv"] = fiskal.format_decimal(iznos_oslob_pdv)
        if iznos_ne_podl_opor:
            tax_data["IznosNePodlOpor"] = fiskal.format_decimal(iznos_ne_podl_opor)
        if iznos_marza:
            tax_data["IznosMarza"] = fiskal.format_decimal(iznos_marza)
        return tax_data

    def _prepare_fisk_racun_taxes(self, factory):
        res = {}
        tax_data = self._get_fisk_tax_values()
        for pdv in tax_data["Pdv"]:
            if not res.get("Pdv"):
                res["Pdv"] = []
            _pdv = tax_data["Pdv"][pdv]
            porez = factory.type_factory.PorezType(
                Stopa=fiskal.format_decimal(pdv),
                Osnovica=fiskal.format_decimal(_pdv["Osnovica"]),
                Iznos=fiskal.format_decimal(_pdv["Iznos"]),
            )
            res["Pdv"].append(porez)
        for pnp in tax_data["Pnp"]:
            if not res.get("Pnp"):
                res["Pnp"] = []
            _pnp = tax_data["Pnp"][pnp]
            porez = factory.type_factory.PorezType(
                Stopa=fiskal.format_decimal(pnp),
                Osnovica=fiskal.format_decimal(_pnp["Osnovica"]),
                Iznos=fiskal.format_decimal(_pnp["Iznos"]),
            )
            res["Pnp"].append(porez)

        # - currenty no such
        # for ost in tax_data['OstaliPor']:
        #     _ost = tax_data['OstaliPor'][ost]
        #     porez = factory.type_factory.Porez
        #     porez.Naziv = _ost['Naziv']
        #     porez.Stopa = fiskal.format_decimal(ost)
        #     porez.Osnovica = fiskal.format_decimal(_ost['Osnovica'])
        #     porez.Iznos = fiskal.format_decimal(_pnp['Iznos'])
        #     racun.OstaliPor.Porez.append(porez)

        for nak in tax_data["Naknade"]:
            if not res.get("Naknade"):
                res["Naknade"] = []
            naziv, iznos = nak
            naknada = factory.type_factory.Naknada(
                NazivN=naziv, IznosN=fiskal.format_decimal(iznos)
            )
            res["Naknade"].append(naknada)

        if tax_data.get("IznosOslobPdv", None):
            res["IznosOslobPdv"] = tax_data["IznosOslobPdv"]

        return res

    def _get_fisk_racun_type(self, factory, msg_type):
        return factory.type_factory.RacunType

    def _prepare_fisk_racun(self, factory, fiskal_data, msg_type):
        porezi = self._prepare_fisk_racun_taxes(factory)
        BrRac = factory.type_factory.BrojRacunaType(
            BrOznRac=fiskal_data["racun"][0],
            OznPosPr=fiskal_data["racun"][1],
            OznNapUr=fiskal_data["racun"][2],
        )
        pdv, pnp = None, None
        if porezi.get("Pdv", None):
            pdv = factory.type_factory.PdvType(Porez=porezi["Pdv"])
        if porezi.get("Pnp", None):
            pnp = factory.type_factory.PorezNaPotrosnjuType(Porez=porezi["Pnp"])
        oib_company = self.company_id.partner_id.company_registry
        if self.company_id.l10n_hr_fiskal_cert_id.cert_type == "demo":
            # demo cert na tudjoj bazi... onda ide oib iz certa
            cert_oib = self.company_id.l10n_hr_fiskal_cert_id.cert_oib
            oib_company = cert_oib and cert_oib[2:] or False

        RacunType = self._get_fisk_racun_type(factory, msg_type)
        racun = RacunType(
            Oib=oib_company,
            USustPdv=self.company_id.l10n_hr_fiskal_taxative,
            DatVrijeme=self.l10n_hr_fiskal_dat_vrijeme,
            OznSlijed=self.l10n_hr_fiskal_uredjaj_id.prostor_id.sljed_racuna,
            BrRac=BrRac,
            Pdv=pdv,
            Pnp=pnp,
            IznosOslobPdv=porezi.get("IznosOslobPdv", None),
            IznosMarza=porezi.get("IznosMarza", None),
            IznosNePodlOpor=porezi.get("IznosNePodlOpor", None),
            # Naknade=ws_naknade,
            IznosUkupno=self._l10n_hr_fiskal_iznos_ukupno(),
            NacinPlac=self.l10n_hr_account_payment_type_id and self.l10n_hr_account_payment_type_id.code or 'O', # TODO: reviewers, say if OK
            OibOper=self.l10n_hr_fiskal_user_id.company_registry,
            ZastKod=self.l10n_hr_zki,
            NakDost=self.l10n_hr_late_delivery,
            ParagonBrRac=self.l10n_hr_paragon_br or None,
            # See Fiskalizacija Tehnička specifikacija, section 13: Errors
            # error v125: "Trenutno ne postoje 'Ostali porezi'"
            OstaliPor=None,
            # error v141: Polje 'Specifična namjena' je namijenjeno za buduće potrebe.
            SpecNamj=None,
            #OibPrimateljaRacuna=self.partner_id.type == 'company' and self.partner_id.company_registry or ''
        )
        if self.partner_id.is_company:
            racun.OibPrimateljaRacuna = self.partner_id.company_registry or ''

        return racun

    def _validate_fisk_racun_pnp(self, racun):
        """Provjeri da PNP na fisk racunu po stopi odgovara stavkama Odoo racuna"""
        digits = self.currency_id.decimal_places
        expected = {}

        def get_vals(tax):
            return expected.setdefault(
                fiskal.format_decimal(tax.amount), {'Osnovica': 0.0, 'Iznos': 0.0, 'lines': 0})

        for line in self.line_ids:
            if line.display_type == 'tax' and line.tax_line_id.l10n_hr_fiskal_type == 'Pnp':
                get_vals(line.tax_line_id)['Iznos'] -= line.balance
            elif line.display_type == 'product':
                for tax in line.tax_ids.flatten_taxes_hierarchy():
                    if tax.l10n_hr_fiskal_type == 'Pnp':
                        vals = get_vals(tax)
                        vals['Osnovica'] -= line.balance
                        vals['lines'] += 1

        sent = {porez.Stopa: porez for porez in (racun.Pnp and racun.Pnp.Porez or [])}
        for stopa in set(expected) | set(sent):
            vals = expected.get(stopa, {'Osnovica': 0.0, 'Iznos': 0.0, 'lines': 0})
            osnovica = float(sent[stopa].Osnovica) if stopa in sent else 0.0
            iznos = float(sent[stopa].Iznos) if stopa in sent else 0.0
            if stopa not in sent and not float_compare(vals['Iznos'], 0.0, precision_digits=digits):
                # porez zaokruzen na 0.00 nema stavku poreza pa se ne salje
                continue
            if float_compare(iznos, vals['Iznos'], precision_digits=digits):
                _logger.error(f"Iznos PNP-a {stopa}% na fisk računu se razlikuje od iznosa na Odoo računu: {iznos} != {vals['Iznos']}")
                raise ValidationError(_('Iznos poreza na potrošnju na fisk računu se razlikuje od iznosa na Odoo računu'))
            # NOTE: kod globalnog zaokruzivanja poreza osnovica moze odstupati do pola centa po stavci
            tolerance = vals['lines'] * 0.5 * 10 ** -digits
            if (
                self.company_id.tax_calculation_rounding_method != 'round_globally'
                or float_compare(abs(osnovica - vals['Osnovica']), tolerance, precision_digits=digits + 1) > 0
            ) and float_compare(osnovica, vals['Osnovica'], precision_digits=digits):
                _logger.error(f"Osnovica PNP-a {stopa}% na fisk računu se razlikuje od osnovice na Odoo računu: {osnovica} != {vals['Osnovica']}")
                raise ValidationError(_('Osnovica poreza na potrošnju na fisk računu se razlikuje od osnovice na Odoo računu'))

    def _validate_fisk_racun(self, racun):
        """Provjeri ispravnost generiranog fisk racuna prije slanja"""
        racun_osnovica = (
            (racun.Pdv and sum([float(porez.Osnovica) for porez in racun.Pdv.Porez]) or 0.0)
            + float(racun.IznosOslobPdv or 0.0)
        )
        pdv_iznos = racun.Pdv and sum([float(porez.Iznos) for porez in racun.Pdv.Porez]) or 0.0
        pnp_iznos = racun.Pnp and sum([float(porez.Iznos) for porez in racun.Pnp.Porez]) or 0.0
        # NOTE: ako je ukupni iznos računa negativan tada je negativna i osnovica računa
        # NOTE: ako tvrtka nije u sustavu PDV-a, tada je osnovica jednaka ukupnom iznosu racuna
        # umanjenom za porez na potrosnju
        if not racun.USustPdv:
            racun_osnovica = float(racun.IznosUkupno) - pnp_iznos
        amount_untaxed = (
            round(float(racun.IznosUkupno),self.currency_id.decimal_places) < 0 and
            self.amount_untaxed * (-1) or
            self.amount_untaxed)
        # NOTE: provjera da li iznos poreza na fisk racunu odgovora iznosu odoo poreza
        tax_amount = sum(self.line_ids.filtered(
            lambda l: l.display_type == 'tax' and l.tax_line_id.l10n_hr_fiskal_type == 'Pdv').mapped('balance')) * (-1)
        if float_compare(pdv_iznos, tax_amount, precision_digits=self.currency_id.decimal_places):
            _logger.error(f'Iznos poreza na fisk računu se razlikuje od iznosa poreza na Odoo računu: {pdv_iznos} != {tax_amount}. Preciznost: {self.currency_id.decimal_places}')
            raise ValidationError(_('Iznos poreza na fisk računu se razlikuje od iznosa poreza na Odoo računu'))
        self._validate_fisk_racun_pnp(racun)
        # NOTE: provjera da li je osnovica na Odoo računu isto osnovici koju fiskaliziramo
        # kao iznos osnovice koji fiskaliziramo dovoljno dobro je uzeti osnovice Pdv-a koje fiskaliziramo
        # TODO: za sada nisu podržani dodani porezi, naknade, ...
        if float_compare(racun_osnovica, amount_untaxed, precision_digits=self.currency_id.decimal_places):
            _logger.error(f'Osnovica na fisk računu se razlikuje od osnovice na Odoo računu: {racun_osnovica} != {amount_untaxed}. Preciznost: {self.currency_id.decimal_places}')
            raise ValidationError(_('Osnovica na fisk računu se razlikuje od osnovice na Odoo računu'))
        # NOTE: provjera da li suma osnovice i poreza sa fisk računa odgovara ukupno iznosu odoo računa
        if float_compare(
            (racun_osnovica + pdv_iznos + pnp_iznos),
            float(racun.IznosUkupno),
            precision_digits=self.currency_id.decimal_places):
            _logger.error(f'Osnovica + Iznosi poreza ne odgovaraju ukupnom iznosu na fisk računu: {racun_osnovica + pdv_iznos + pnp_iznos} != {racun.IznosUkupno}. Preciznost: {self.currency_id.decimal_places}')
            raise ValidationError(_('Osnovica + Iznosi poreza ne odgovaraju ukupnom iznosu na fisk računu'))

    def _fisk_msg_type(self):
        """Return list of fis messge types that should be fiscalized."""
        return ["racuni", "provjera"]

    def _handle_fisk_response(self, response, msg_type):
        """Update invoice with received data"""
        # NOTE: write JIR number if it is received in resonse
        if hasattr(response, "Jir") and not self.l10n_hr_jir:
            self.l10n_hr_jir = response.Jir

    def fiskaliziraj(self, msg_type="racuni", delay_fiscalization=False):
        """
        Fiskalizira jedan izlazni racun ili point of sale račun
        msg_type : Racun,
        delay_fiscalization : odgodi poziv servisa za fiskalizaciju (generira se samo ZKI broj),
        """

        # exit if fiscalization is not needed for invoice
        if not self._l10n_hr_fiscalization_needed(msg_type):
            return False

        # don't fiscalize invoice if invoie alreday has jir
        if self.l10n_hr_jir and len(self.l10n_hr_jir) > 30 and msg_type == 'racun':
            # existing in shema 1.4 not in 1.5!
            msg_type = 'provjera'
        if self.l10n_hr_zki and not self.l10n_hr_jir and not self.l10n_hr_late_delivery:
            # imam ZKI, nemam jir = naknadna dostava
            self.l10n_hr_late_delivery = True
        time_start = self.company_id.get_l10n_hr_time_formatted()
        if not self.l10n_hr_fiskal_user_id:
            # MUST USE CURRENT user for fiscalization!
            # Except in case of paragon račun? or naknadna dostava?
            # but then it should be manualy entered already!
            self.l10n_hr_fiskal_user_id = self.invoice_user_id.partner_id.id

        errors = self._l10n_hr_post_fiskal_check()
        if errors:
            msg = _("Fiscalisation not possible: \n")
            msg += "\n".join(errors)
            raise ValidationError(msg)

        fiskal_data = self.company_id.get_fiskal_data()
        fiskal_data["time"] = time_start
        fis_racun = self.l10n_hr_fiskalni_broj.split(
            self.company_id.l10n_hr_fiskal_separator
        )
        assert len(fis_racun) == 3, "Invoice must be assembled using 3 values!"
        fiskal_data["racun"] = fis_racun
        # Freeze DatVrijeme / IznosUkupno before anything is signed or sent
        self._l10n_hr_fiskal_freeze_dat_vrijeme()
        if not self.l10n_hr_zki:
            if fiskal_data["demo"]:
                # uzimam oib iz certifikata, bez obzira na company oib
                oib = fiskal_data["cert_oib"]
            else:
                oib = fiskal_data["company_oib"]

            zki_datalist = [
                oib,
                self._l10n_hr_fiskal_racun_datetime(),
                fis_racun[0],
                fis_racun[1],
                fis_racun[2],
                self._l10n_hr_fiskal_iznos_ukupno(),
            ]
            fisk = fiskal.Fiskalizacija(fiskal_data=fiskal_data)
            self.l10n_hr_zki = fiskal.generate_zki(
                zki_datalist=zki_datalist, signer=fisk.signer
            )
        fisk = fiskal.Fiskalizacija(fiskal_data=fiskal_data)

        # NOTE: call right service proxy
        # list of available services is in FiskalizacijaService.wsdl
        try:
            service_proxy = fisk.client.service[msg_type]
        except:
            raise ValidationError(_("Service proxy %s not found", msg_type))

        if msg_type in self._fisk_msg_type():
            racun = self._prepare_fisk_racun(fisk, fiskal_data, msg_type)
            self._validate_fisk_racun(racun)
            zaglavlje = fisk.create_request_header()  # self._create_fiskal_header(fisk)
            req_kw = dict(Zaglavlje=zaglavlje, Racun=racun)
            response = None
            odoo_error = {}
            # NOTE: skip calling FINA fisc service
            if delay_fiscalization:
                self.company_id.create_fiskal_log(msg_type, fisk, {'delay_message': True}, time_start, self)
                return False
            # NOTE: call FINA fisc service
            try:
                response = fisk._call_service(service_proxy, req_kw)
                self.company_id.create_fiskal_log(msg_type, fisk, response, time_start, self)
                self._handle_fisk_response(response, msg_type)
            except AttributeError as e:
                odoo_error = {'error_message': str(e) + '\n' + str(e.obj)}
            except Exception as e:
                # NOTE: handle cases when response is not received from FINA
                odoo_error = {'error_message': e.args [0]}
            # log odoo error
            if odoo_error.get('error_message'):
                self.company_id.create_fiskal_log(msg_type, fisk, odoo_error, time_start, self)
            # raise error
            error_message = response and hasattr(response, 'error_message') and response['error_message']  or odoo_error.get('error_message')
            if error_message and not self.company_id.l10n_hr_fiskal_silent_error_logging:
                raise ValidationError(_("Fiscalization Error:\n %s") % error_message)
            return True
