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

/** Draft document (Commande or Facture) with product lines at the product's own price, validated, PDF generated. */
function validated_document($doc, $soc, $lines)
{
	global $user, $langs;
	$doc->socid = $soc->id;
	$doc->date = dol_now();
	$doc->cond_reglement_id = $soc->cond_reglement_id;
	$doc->mode_reglement_id = $soc->mode_reglement_id;
	check($doc->create($user), $doc, 'create '.get_class($doc));
	foreach ($lines as $label => $qty) {
		$p = product($label);
		check($doc->addline('', $p->price, $qty, $p->tva_tx, 0, 0, $p->id), $doc, "line $label");
	}
	$doc->fetch($doc->id);
	$result = $doc instanceof Facture ? $doc->validate($user) : $doc->valid($user);
	check($result, $doc, 'validate '.get_class($doc));
	$doc->fetch($doc->id);
	check($doc->generateDocument($doc->model_pdf, $langs), $doc, 'PDF');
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

	case 'H1':
		$order = new Commande($db);
		$order->model_pdf = getDolGlobalString('COMMANDE_ADDON_PDF');
		validated_document($order, thirdparty('Microsoft'), array('Banana' => 3));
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

	default:
		exit("usage: php solve.php E1|E2|E3|M1|M2|M3|H1|H2|H3\n");
}
echo "$task solved\n";
