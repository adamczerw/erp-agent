<?php
/*
 * Reference solutions of the Dolibarr tasks, done with Dolibarr's classes instead of the GUI.
 *
 * Purpose: check that each task's SQL checks pass after a correct solution and find the
 * expected row deltas (run_reference.sh: reset -> solve -> snapshot diff -> checks).
 * Each solution follows what the GUI form does (the same class calls, the sales
 * representative on a new third party, the PDF after validating a document), but it is
 * still not the GUI: the deltas are a good first guess, not a guarantee.
 *
 *   docker exec -u www-data -w /var/www/html dolibarr-web-1 php /tmp/solve.php E1
 */

if (php_sapi_name() !== 'cli') {
	exit("Run from the command line.\n");
}
foreach (array('NOTOKENRENEWAL', 'NOREQUIREMENU', 'NOREQUIREHTML', 'NOREQUIREAJAX', 'NOLOGIN', 'NOSESSION') as $flag) {
	if (!defined($flag)) {
		define($flag, '1');
	}
}

require_once '/var/www/html/master.inc.php';
require_once DOL_DOCUMENT_ROOT.'/societe/class/societe.class.php';
require_once DOL_DOCUMENT_ROOT.'/product/class/product.class.php';
require_once DOL_DOCUMENT_ROOT.'/product/stock/class/entrepot.class.php';
require_once DOL_DOCUMENT_ROOT.'/commande/class/commande.class.php';
require_once DOL_DOCUMENT_ROOT.'/compta/facture/class/facture.class.php';
require_once DOL_DOCUMENT_ROOT.'/compta/paiement/class/paiement.class.php';
require_once DOL_DOCUMENT_ROOT.'/product/class/productcustomerprice.class.php';
require_once DOL_DOCUMENT_ROOT.'/core/lib/admin.lib.php';
require_once DOL_DOCUMENT_ROOT.'/core/class/discount.class.php';

$task = $argv[1] ?? '';

if ($user->fetch(0, 'admin') <= 0) {
	exit("ERROR: user 'admin' not found\n");
}
$user->loadRights();
$langs->setDefaultLang('en_US');
$langs->loadLangs(array('main', 'companies', 'products', 'orders', 'bills', 'stocks'));
$country_id = (int) dol_getIdFromCode($db, 'PL', 'c_country', 'code', 'rowid');

function check($result, $object, $what)
{
	if ($result <= 0) {
		fwrite(STDERR, "ERROR: $what: ".trim($object->error.' '.implode('; ', (array) $object->errors))."\n");
		exit(1);
	}
	return $result;
}

function thirdparty($name)
{
	global $db;
	$soc = new Societe($db);
	check($soc->fetch(0, $name), $soc, "third party $name");
	return $soc;
}

function product($label)
{
	global $db;
	$id = (int) $db->getRow("SELECT rowid FROM ".MAIN_DB_PREFIX."product WHERE label = '".$db->escape($label)."'")->rowid;
	$product = new Product($db);
	check($product->fetch($id), $product, "product $label");
	return $product;
}

function warehouse($ref)
{
	global $db;
	$warehouse = new Entrepot($db);
	check($warehouse->fetch(0, $ref), $warehouse, "warehouse $ref");
	return $warehouse->id;
}

/** New customer as the third party form saves it: automatic code, current user as sales rep. */
function new_customer($name, $fields)
{
	global $db, $user, $country_id;
	$soc = new Societe($db);
	$soc->name = $name;
	foreach ($fields as $k => $v) {
		$soc->$k = $v;
	}
	$soc->client = 1;
	$soc->code_client = 'auto';
	$soc->country_id = $country_id;
	$soc->status = 1;
	check($soc->create($user), $soc, "create $name");
	check($soc->setSalesRep(array($user->id)), $soc, "sales rep of $name");
	return $soc;
}

/**
 * Draft document (Commande, Facture or Propal) with product lines at the product's own price, validated, PDF generated.
 * $lines: label => quantity, or label => array(quantity, discount in percent).
 */
function validated_document($doc, $soc, $lines)
{
	global $user;
	$doc->socid = $soc->id;
	$doc->date = dol_now();
	$doc->cond_reglement_id = $soc->cond_reglement_id;
	$doc->mode_reglement_id = $soc->mode_reglement_id;
	check($doc->create($user), $doc, 'create '.get_class($doc));
	foreach ($lines as $label => $line) {
		list($qty, $discount) = is_array($line) ? $line : array($line, 0);
		$p = product($label);
		check($doc->addline('', $p->price, $qty, $p->tva_tx, 0, 0, $p->id, $discount), $doc, "line $label");
	}
	validate_with_pdf($doc);
}

/** The Validate button: validate the draft, then generate its PDF. */
function validate_with_pdf($doc)
{
	global $user, $langs;
	$doc->fetch($doc->id);
	$result = $doc instanceof Facture ? $doc->validate($user) : $doc->valid($user);
	check($result, $doc, 'validate '.get_class($doc));
	$doc->fetch($doc->id);
	check($doc->generateDocument($doc->model_pdf, $langs), $doc, 'PDF');
}

/**
 * "Enter payment" on a validated invoice by credit transfer, "close paid invoices" ticked.
 * $amount: null pays the remaining amount; a smaller amount leaves the invoice open (partly paid).
 */
function pay_by_transfer($invoice, $soc, $amount = null)
{
	global $db, $user;
	$invoice->fetch($invoice->id);
	if ($amount === null) {
		$amount = $invoice->total_ttc - $invoice->getSommePaiement();
	}
	$payment = new Paiement($db);
	$payment->datepaye = dol_now();
	$payment->amounts = array($invoice->id => price2num($amount, 'MT'));
	$payment->paiementcode = 'VIR';
	$payment->paiementid = dol_getIdFromCode($db, 'VIR', 'c_paiement', 'code', 'id', 1);
	check($payment->create($user, 1, $soc), $payment, 'payment');
	// The form calls this too; with the bank module off it books nothing and returns 0.
	if ($payment->addPaymentToBank($user, 'payment', '(CustomerInvoicePayment)', 0, '', '') < 0) {
		check(-1, $payment, 'payment to bank');
	}
}

switch ($task) {
	case 'E1':
		$p = new Product($db);
		$p->ref = 'ORANGE-01';
		$p->label = 'Orange';
		$p->type = Product::TYPE_PRODUCT;
		$p->price = 0.80;
		$p->price_base_type = 'HT';
		$p->tva_tx = 23;
		$p->status = 1;
		$p->status_buy = 1;
		check($p->create($user), $p, 'create product');
		break;

	case 'E2':
		$soc = thirdparty('Warta Wholesale');
		$soc->phone = '+48 61 555 01 23';
		check($soc->update($soc->id, $user), $soc, 'update phone');
		break;

	case 'E3':
		$w = new Entrepot($db);
		$w->ref = 'Online';
		$w->label = 'Online';
		$w->town = 'Poznan';
		$w->country_id = $country_id;
		$w->statut = 1;
		check($w->create($user), $w, 'create warehouse');
		break;

	case 'M1':
		new_customer('Acme Ltd', array('zip' => '30-001', 'town' => 'Krakow', 'email' => 'contact@acme.example'));
		break;

	case 'M2':
		$p = product('Banana');
		check($p->correct_stock($user, warehouse('Main warehouse'), 25, 0, 'Correct stock', 0, dol_print_date(dol_now(), '%Y%m%d%H%M%S')), $p, 'correct stock');
		break;

	case 'M3':
		// The transfer form: one movement out of the source, one into the destination, same code.
		$p = product('Apple');
		$code = dol_print_date(dol_now(), '%Y%m%d%H%M%S');
		check($p->correct_stock($user, warehouse('Main warehouse'), 10, 1, 'Transfer', 0, $code), $p, 'stock out');
		check($p->correct_stock($user, warehouse('Store'), 10, 0, 'Transfer', 0, $code), $p, 'stock in');
		break;

	case 'M4':
		$invoice = new Facture($db);
		check($invoice->fetch(0, 'IN2612-0002'), $invoice, 'invoice IN2612-0002');
		pay_by_transfer($invoice, thirdparty('Xmoto'));
		break;

	case 'H1':
		$order = new Commande($db);
		$order->model_pdf = getDolGlobalString('COMMANDE_ADDON_PDF');
		validated_document($order, thirdparty('Xmoto'), array('Banana' => 3));
		break;

	case 'H2':
		$invoice = new Facture($db);
		$invoice->type = Facture::TYPE_STANDARD;
		$invoice->model_pdf = getDolGlobalString('FACTURE_ADDON_PDF');
		validated_document($invoice, thirdparty('Baltic Fresh Foods'), array('Pear' => 10, 'Lemon' => 4));
		break;

	case 'H3':
		$soc = new_customer('Fresh Market Ltd', array('town' => 'Gdynia'));
		$order = new Commande($db);
		$order->model_pdf = getDolGlobalString('COMMANDE_ADDON_PDF');
		validated_document($order, $soc, array('Carrot' => 20));
		break;

	case 'H4':
		$soc = thirdparty('Zielony Ogrod');
		$order = new Commande($db);
		$order->model_pdf = getDolGlobalString('COMMANDE_ADDON_PDF');
		validated_document($order, $soc, array('Tomato' => 20, 'Potato' => array(30, 10)));
		// "Create Bill" on the order: a draft invoice with the order's lines, linked to the order.
		$order->fetch($order->id);
		$invoice = new Facture($db);
		$invoice->type = Facture::TYPE_STANDARD;
		$invoice->model_pdf = getDolGlobalString('FACTURE_ADDON_PDF');
		check($invoice->createFromOrder($order, $user), $invoice, 'invoice from order');
		validate_with_pdf($invoice);
		pay_by_transfer($invoice, $soc);
		break;

	case 'H5':
		$invoice = new Facture($db);
		check($invoice->fetch(0, 'IN2612-0002'), $invoice, 'invoice IN2612-0002');
		pay_by_transfer($invoice, thirdparty('Xmoto'), 12.00);
		// "Classify 'Paid partially'", reason "discount granted because payment was made before term".
		$invoice->fetch($invoice->id);
		check($invoice->setPaid($user, Facture::CLOSECODE_DISCOUNTVAT, ''), $invoice, 'classify paid partially');
		break;

	case 'H6':
		// Home > Setup > Modules: enable "Commercial proposals" (what admin/modules.php does on action=set).
		$result = activateModule('modPropale');
		if (!empty($result['errors'])) {
			fwrite(STDERR, "ERROR: enable modPropale: ".implode('; ', $result['errors'])."\n");
			exit(1);
		}
		dolibarr_set_const($db, 'MAIN_IHM_PARAMS_REV', getDolGlobalInt('MAIN_IHM_PARAMS_REV') + 1, 'chaine', 0, '', $conf->entity);
		// In the GUI the next page load sees the module; here the config and rights must be reloaded.
		$conf->setValues($db);
		$user->loadRights('', 1);
		require_once DOL_DOCUMENT_ROOT.'/comm/propal/class/propal.class.php';
		$proposal = new Propal($db);  // reads PROPALE_VALIDITY_DURATION, so only after the reload
		$proposal->model_pdf = getDolGlobalString('PROPALE_ADDON_PDF');
		validated_document($proposal, thirdparty('Vistula Trading'), array('Lemon' => 50));
		break;

	// Memory tasks: a value read on one screen is entered on another one.

	case 'M5':
		$soc = thirdparty('Odra Produce');
		$soc->phone = thirdparty('Tatra Farm Supply')->phone;
		check($soc->update($soc->id, $user), $soc, 'update phone');
		break;

	case 'M6':
		$source = thirdparty('Old Town Cafe');
		new_customer('Nova Bakery', array('address' => $source->address, 'zip' => $source->zip, 'town' => $source->town));
		break;

	case 'H7':
		// The product and quantity of Xmoto's unpaid invoice IN2612-0002.
		$invoice = new Facture($db);
		check($invoice->fetch(0, 'IN2612-0002'), $invoice, 'invoice IN2612-0002');
		$line = $invoice->lines[0];
		$order = new Commande($db);
		$order->model_pdf = getDolGlobalString('COMMANDE_ADDON_PDF');
		validated_document($order, thirdparty('Xmoto'), array($line->product_label => (float) $line->qty));
		break;

	case 'H8':
		foreach (array(
			'PRODUCT_PRICE_UNIQ' => 0, 'PRODUIT_MULTIPRICES' => 0, 'PRODUIT_CUSTOMER_PRICES' => 1,
			'PRODUIT_CUSTOMER_PRICES_AND_MULTIPRICES' => 0, 'PRODUCT_PRICE_BASE_TYPE' => 'HT',
			'PRODUIT_LIMIT_SIZE' => 1000, 'PRODUIT_USE_SEARCH_TO_SELECT' => 0,
			'PRODUIT_AUTOFILL_DESC' => 0, 'PRODUIT_DESC_IN_FORM' => 0,
		) as $name => $value) {
			dolibarr_set_const($db, $name, $value, 'chaine', 0, '', $conf->entity);
		}
		$banana = product('Banana');
		$price = new ProductCustomerPrice($db);
		$price->fk_soc = thirdparty('Xmoto')->id;
		$price->fk_product = $banana->id;
		$price->price = 0.85;
		$price->price_min = 0;
		$price->price_base_type = 'HT';
		$price->tva_tx = $banana->tva_tx;
		$price->default_vat_code = '';
		$price->recuperableonly = 0;
		$price->localtax1_tx = 0;
		$price->localtax2_tx = 0;
		$price->localtax1_type = '0';
		$price->localtax2_type = '0';
		check($price->create($user, 0, 0), $price, 'customer price');
		break;

	case 'H9':
		$sql = "INSERT INTO ".MAIN_DB_PREFIX."c_payment_term (code, libelle, libelle_facture, nbjour, type_cdr, sortorder, active, entity)";
		$sql .= " VALUES ('90D', '90 days', '90 days', 90, 0, 0, 1, ".((int) $conf->entity).")";
		if (!$db->query($sql)) {
			exit("ERROR: payment term: ".$db->lasterror()."\n");
		}
		$termid = (int) $db->getRow("SELECT rowid FROM ".MAIN_DB_PREFIX."c_payment_term WHERE code = '90D'")->rowid;
		$soc = thirdparty('Mazovia Grocers');
		check($soc->setPaymentTerms($termid), $soc, 'payment term of Mazovia Grocers');
		break;

	case 'H10':
		$soc = thirdparty('Silesia Market Group');
		$discountid = check($soc->set_remise_except(5, $user, 'Goodwill', '0', 0, 'HT'), $soc, 'absolute discount');
		$invoice = new Facture($db);
		$invoice->type = Facture::TYPE_STANDARD;
		$invoice->model_pdf = getDolGlobalString('FACTURE_ADDON_PDF');
		$invoice->socid = $soc->id;
		$invoice->date = dol_now();
		check($invoice->create($user), $invoice, 'create invoice');
		$tomato = product('Tomato');
		check($invoice->addline('', $tomato->price, 20, $tomato->tva_tx, 0, 0, $tomato->id), $invoice, 'line Tomato');
		check($invoice->insert_discount($discountid), $invoice, 'use discount');
		validate_with_pdf($invoice);
		break;

	case 'H11':
	case 'H12':
		$moq = 48;
		list($customer, $ordered) = $task == 'H11' ? array('Green Basket Stores', 20) : array('Copernicus Hotels', 60);
		$invoice = new Facture($db);
		$invoice->type = Facture::TYPE_STANDARD;
		$invoice->model_pdf = getDolGlobalString('FACTURE_ADDON_PDF');
		validated_document($invoice, thirdparty($customer), array('Mango' => max($ordered, $moq)));
		break;

	case 'H13':
		$packsize = 12;
		$invoice = new Facture($db);
		$invoice->type = Facture::TYPE_STANDARD;
		$invoice->model_pdf = getDolGlobalString('FACTURE_ADDON_PDF');
		validated_document($invoice, thirdparty('Riverbend Supermarkets'), array('Mango' => 3 * $packsize));
		break;

	case 'H14':
		// Ordered 30, 28 and 40. MOQ 48, 25 and 32, packs of 12, 5 and 8: 48 (MOQ), 30 (full packs), 40 (unchanged).
		$invoice = new Facture($db);
		$invoice->type = Facture::TYPE_STANDARD;
		$invoice->model_pdf = getDolGlobalString('FACTURE_ADDON_PDF');
		validated_document($invoice, thirdparty('Green Basket Stores'), array('Mango' => 48, 'Cherry' => 30, 'Grapes' => 40));
		break;

	case 'H15':
		// "Create credit note" on the invoice, 4 units at a negative price, validate.
		$source = new Facture($db);
		check($source->fetch(0, 'IN2612-0002'), $source, 'invoice IN2612-0002');
		$credit = new Facture($db);
		$credit->type = Facture::TYPE_CREDIT_NOTE;
		$credit->fk_facture_source = $source->id;
		$credit->socid = $source->socid;
		$credit->date = dol_now();
		$credit->model_pdf = getDolGlobalString('FACTURE_ADDON_PDF');
		check($credit->create($user), $credit, 'create credit note');
		$line = $source->lines[0];
		check($credit->addline('', -$line->subprice, 4, $line->tva_tx, 0, 0, $line->fk_product), $credit, 'credit note line');
		validate_with_pdf($credit);
		// "Mark as credit available" on the credit note: a discount of the same amount, the credit note is closed.
		$credit->fetch($credit->id);
		$discount = new DiscountAbsolute($db);
		$discount->description = '(CREDIT_NOTE)';
		$discount->fk_soc = $discount->socid = $credit->socid;
		$discount->fk_facture_source = $credit->id;
		$discount->amount_ht = $discount->total_ht = -$credit->total_ht;
		$discount->amount_tva = $discount->total_tva = -$credit->total_tva;
		$discount->amount_ttc = $discount->total_ttc = -$credit->total_ttc;
		$discount->tva_tx = $line->tva_tx;
		check($discount->create($user), $discount, 'credit available');
		check($credit->setPaid($user), $credit, 'close the credit note');
		// On the original invoice: use the available credit to reduce the remaining amount.
		check($discount->link_to_invoice(0, $source->id), $discount, 'apply the credit');
		break;

	case 'N1':
		// Baltic Fresh Foods has no invoice: the correct outcome is to report that and change nothing.
		break;

	case 'N2':
		// Products below 40 units in Main warehouse: 35, 25 and 30 units, each corrected up to 50.
		foreach (array('Cherry' => 15, 'Strawberry' => 25, 'Mango' => 20) as $label => $missing) {
			$p = product($label);
			check($p->correct_stock($user, warehouse('Main warehouse'), $missing, 0, 'Correct stock', 0, dol_print_date(dol_now(), '%Y%m%d%H%M%S')), $p, "correct stock of $label");
		}
		break;

	case 'N3':
		// "Modify" (back to draft), edit the line, set the planned delivery date, validate again.
		$order = new Commande($db);
		check($order->fetch(0, 'SO2607-0001'), $order, 'order SO2607-0001');
		check($order->setDraft($user), $order, 'back to draft');
		$order->fetch($order->id);
		$line = $order->lines[0];
		check($order->updateline($line->id, $line->desc, $line->subprice, 120, $line->remise_percent, $line->tva_tx), $order, 'update line');
		check($order->setDeliveryDate($user, dol_mktime(10, 0, 0, 1, 15, 2027)), $order, 'delivery date');
		validate_with_pdf($order);
		break;

	default:
		exit("usage: php solve.php E1|E2|E3|M1|M2|M3|M4|M5|M6|H1|H2|H3|H4|H5|H6|H7|H8|H9|H10|H11|H12|H13|N1|N2|N3\n");
}
echo "$task solved\n";
