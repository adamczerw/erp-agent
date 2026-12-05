<?php
/*
 * Seed the Dolibarr test bench with invented, deterministic data:
 * 50 third parties (40 customers, 10 prospects) and 20 fruit and vegetable products
 * with initial stock in the two baseline warehouses.
 *
 * Uses Dolibarr's own classes (Societe::create, Product::create, Product::correct_stock),
 * so customer codes, sales representatives, price fields and stock tables are filled in
 * the same way as through the GUI. All names are invented; ASCII only (the agent types ASCII).
 *
 * Run inside the web container, as the web server user, on the baseline:
 *
 *   docker cp seed.php dolibarr-web-1:/tmp/seed.php
 *   docker exec -u www-data -w /var/www/html dolibarr-web-1 php /tmp/seed.php
 *
 * Everything runs in one transaction: on any error nothing is written. The script refuses
 * to run twice (it stops if any of its products already exists). After checking the result
 * in the GUI, save it as the new baseline with checkpoint.sh.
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

const VAT_RATE = 23;       // same as the baseline products
const ADMIN_LOGIN = 'admin';

// name, street, zip, town
$companies = array(
	array('Nordwind Logistics Sp. z o.o.', 'ul. Portowa 14', '81-310', 'Gdynia'),
	array('Baltic Fresh Foods', 'ul. Dluga 3', '80-001', 'Gdansk'),
	array('Zielony Ogrod', 'ul. Florianska 22', '30-002', 'Krakow'),
	array('Vistula Trading', 'ul. Marszalkowska 101', '00-001', 'Warsaw'),
	array('Amber Coast Retail', 'ul. Monte Cassino 8', '81-701', 'Sopot'),
	array('Silesia Market Group', 'ul. Mariacka 5', '40-001', 'Katowice'),
	array('Mazovia Grocers', 'ul. Zeromskiego 41', '26-600', 'Radom'),
	array('Tatra Farm Supply', 'ul. Krupowki 17', '34-500', 'Zakopane'),
	array('Odra Produce', 'ul. Swidnicka 30', '50-001', 'Wroclaw'),
	array('Warta Wholesale', 'ul. Polwiejska 12', '60-001', 'Poznan'),
	array('Pomeranian Bakeries', 'al. Wojska Polskiego 60', '70-001', 'Szczecin'),
	array('Green Basket Stores', 'ul. Piotrkowska 120', '90-001', 'Lodz'),
	array('Sunrise Catering', 'ul. Narutowicza 9', '20-001', 'Lublin'),
	array('Bialowieza Organics', 'ul. Lipowa 25', '15-001', 'Bialystok'),
	array('Carpathian Delicatessen', 'ul. 3 Maja 11', '35-001', 'Rzeszow'),
	array('Hanza Food Service', 'ul. Stary Rynek 4', '82-300', 'Elblag'),
	array('Kujawy Agro', 'ul. Gdanska 77', '85-001', 'Bydgoszcz'),
	array('Copernicus Hotels', 'ul. Szeroka 19', '87-100', 'Torun'),
	array('Mill Street Bistro', 'ul. Mlynska 2', '45-001', 'Opole'),
	array('Lakeside Kitchens', 'ul. Kopernika 33', '10-001', 'Olsztyn'),
	array('Golden Grain Cooperative', 'ul. Sienkiewicza 50', '25-001', 'Kielce'),
	array('Riverbend Supermarkets', 'ul. Chrobrego 6', '66-400', 'Gorzow Wielkopolski'),
	array('Northstar Vending', 'ul. Zwyciestwa 88', '75-001', 'Koszalin'),
	array('Old Town Cafe', 'ul. Grodzka 7', '31-001', 'Krakow'),
	array('Harbor Fish & Veg', 'ul. Bema 15', '72-600', 'Swinoujscie'),
	array('Polar Juice Company', 'ul. Zwyciestwa 140', '44-100', 'Gliwice'),
	array('Meadow Dairy & Produce', 'ul. Pilsudskiego 21', '08-110', 'Siedlce'),
	array('Bluebell School Canteens', 'ul. Pulawska 200', '02-001', 'Warsaw'),
	array('Sandomierz Orchards', 'ul. Opatowska 9', '27-600', 'Sandomierz'),
	array('Kaszuby Holiday Resorts', 'ul. Koscielna 3', '83-400', 'Koscierzyna'),
	array('Pine Hill Restaurants', 'ul. Bohaterow Westerplatte 18', '65-001', 'Zielona Gora'),
	array('Eagle Eye Retail', 'al. Najswietszej Maryi Panny 44', '42-200', 'Czestochowa'),
	array('Vineyard Lane Deli', 'ul. Winna 5', '65-002', 'Zielona Gora'),
	array('Brightway Hospital Catering', 'ul. Kilinskiego 99', '91-001', 'Lodz'),
	array('Urban Pantry', 'ul. Grochowska 150', '03-001', 'Warsaw'),
	array('Westgate Foods', 'ul. Chojnowska 31', '59-220', 'Legnica'),
	array('Crossroads Truck Stop', 'ul. Wojska Polskiego 210', '97-300', 'Piotrkow Trybunalski'),
	array('Silver Spoon Events', 'ul. Garbary 48', '61-001', 'Poznan'),
	array('Little Chef Kindergartens', 'ul. Grunwaldzka 82', '80-002', 'Gdansk'),
	array('Granary Bakery Chain', 'ul. Legnicka 65', '51-001', 'Wroclaw'),
	array('Fresh Point Kiosks', 'ul. Chorzowska 27', '40-002', 'Katowice'),
	array('Highland Hostels', 'ul. Jagiellonska 16', '33-300', 'Nowy Sacz'),
	array('Marina Seafood Bar', 'ul. Wiejska 40', '84-150', 'Hel'),
	array('Oak & Ember Steakhouse', 'ul. Karmelicka 13', '30-003', 'Krakow'),
	array('Corner Shop Network', 'ul. Lubartowska 70', '20-002', 'Lublin'),
	array('Kestrel Airline Catering', 'ul. Zwirki i Wigury 1', '02-100', 'Warsaw'),
	array('Royal Castle Hotel', 'ul. Staroscinska 1', '82-200', 'Malbork'),
	array('Blue Lagoon Spa', 'ul. Sloneczna 10', '78-100', 'Kolobrzeg'),
	array('Wildberry Smoothies', 'ul. Chelminska 24', '87-101', 'Torun'),
	array('Stonebridge Wholesale', 'ul. Krakowska 120', '35-002', 'Rzeszow'),
);

// ref, label, selling price excl. VAT, stock in "Main warehouse", stock in "Store".
// Similar names (Green apple, Pineapple, Baby banana) are deliberate distractors for the
// baseline products Apple and Banana.
$products = array(
	array('GREEN-APPLE', 'Green apple', 0.60, 120, 30),
	array('PINEAPPLE', 'Pineapple', 2.50, 40, 10),
	array('BABY-BANANA', 'Baby banana', 0.30, 80, 0),
	array('PEAR', 'Pear', 0.90, 60, 15),
	array('PLUM', 'Plum', 0.40, 90, 25),
	array('CHERRY', 'Cherry', 1.80, 35, 0),
	array('STRAWBERRY', 'Strawberry', 2.20, 25, 10),
	array('GRAPES', 'Grapes', 1.60, 45, 12),
	array('LEMON', 'Lemon', 0.45, 150, 40),
	array('KIWI', 'Kiwi', 0.35, 70, 20),
	array('MANGO', 'Mango', 1.90, 30, 5),
	array('CARROT', 'Carrot', 0.25, 200, 50),
	array('POTATO', 'Potato', 0.20, 300, 80),
	array('TOMATO', 'Tomato', 0.80, 110, 30),
	array('CUCUMBER', 'Cucumber', 0.70, 85, 20),
	array('ONION', 'Onion', 0.30, 160, 45),
	array('GARLIC', 'Garlic', 0.50, 60, 0),
	array('BROCCOLI', 'Broccoli', 1.40, 40, 10),
	array('CABBAGE', 'Cabbage', 1.10, 50, 15),
	array('BELL-PEPPER', 'Bell pepper', 0.95, 75, 20),
);

function fail($message)
{
	global $db;
	$db->rollback();
	fwrite(STDERR, "ERROR: $message\nNothing was written.\n");
	exit(1);
}

function errors_of($object)
{
	return trim($object->error.' '.implode('; ', (array) $object->errors));
}

function slug($name)
{
	return trim(preg_replace('/[^a-z0-9]+/', '-', strtolower(str_replace('&', 'and', $name))), '-');
}

if ($user->fetch(0, ADMIN_LOGIN) <= 0) {
	exit("ERROR: user '".ADMIN_LOGIN."' not found\n");
}
$user->loadRights();

$country_id = (int) dol_getIdFromCode($db, 'PL', 'c_country', 'code', 'rowid');
$warehouses = array();
foreach (array('Main warehouse', 'Store') as $ref) {
	$warehouse = new Entrepot($db);
	if ($warehouse->fetch(0, $ref) <= 0) {
		exit("ERROR: warehouse '$ref' not found: seed the baseline that has both warehouses\n");
	}
	$warehouses[] = $warehouse->id;
}

$db->begin();

foreach ($products as $p) {
	$existing = new Product($db);
	if ($existing->fetch(0, $p[0]) > 0) {
		fail("product {$p[0]} already exists: the database is already seeded");
	}
}

// Third parties: every 5th one is a prospect (client = 2), the others customers (client = 1).
foreach ($companies as $i => $c) {
	$n = $i + 1;
	$prospect = ($n % 5 == 0);
	$soc = new Societe($db);
	$soc->name = $c[0];
	$soc->address = $c[1];
	$soc->zip = $c[2];
	$soc->town = $c[3];
	$soc->country_id = $country_id;
	$soc->client = $prospect ? 2 : 1;
	$soc->fournisseur = 0;
	$soc->code_client = 'auto';
	$soc->status = 1;
	$soc->tva_assuj = 1;
	$soc->phone = sprintf('+48 %02d %03d %02d %02d', 12 + ($n * 7) % 80, (100 + $n * 37) % 1000, ($n * 13) % 100, ($n * 29) % 100);
	$soc->email = 'office@'.slug($c[0]).'.example';
	if (!$prospect) {
		$soc->tva_intra = sprintf('PL%010d', 5250000000 + $n * 7919);
	}
	if ($soc->create($user) <= 0) {
		fail("third party {$c[0]}: ".errors_of($soc));
	}
	// The creation form makes the current user the sales representative.
	if ($soc->add_commercial($user, $user->id) <= 0) {
		fail("sales representative for {$c[0]}: ".errors_of($soc));
	}
}

foreach ($products as $p) {
	list($ref, $label, $price, $main_qty, $store_qty) = $p;
	$product = new Product($db);
	$product->ref = $ref;
	$product->label = $label;
	$product->type = Product::TYPE_PRODUCT;
	$product->price = $price;
	$product->price_base_type = 'HT';
	$product->tva_tx = VAT_RATE;
	$product->status = 1;      // on sale
	$product->status_buy = 1;  // on purchase
	if ($product->create($user) <= 0) {
		fail("product $ref: ".errors_of($product));
	}
	foreach (array($main_qty, $store_qty) as $k => $qty) {
		if ($qty > 0 && $product->correct_stock($user, $warehouses[$k], $qty, 0, 'Initial stock') <= 0) {
			fail("stock of $ref: ".errors_of($product));
		}
	}
}

$db->commit();
printf("Seeded %d third parties and %d products with initial stock.\n", count($companies), count($products));
