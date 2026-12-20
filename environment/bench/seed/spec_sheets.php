<?php
/*
 * Attach supplier specification sheets (PDF) to some seeded products, as if uploaded in
 * the product's "Linked files" tab. Run after seed.php, then save the baseline with
 * checkpoint.sh:
 *
 *   docker cp spec_sheets.php dolibarr-web-1:/tmp/spec_sheets.php
 *   docker exec -u www-data -w /var/www/html dolibarr-web-1 php /tmp/spec_sheets.php
 *
 * Refuses to run when a sheet already exists.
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
require_once DOL_DOCUMENT_ROOT.'/product/class/product.class.php';
require_once DOL_DOCUMENT_ROOT.'/core/lib/files.lib.php';
require_once DOL_DOCUMENT_ROOT.'/core/lib/pdf.lib.php';

if ($user->fetch(0, 'admin') <= 0) {
	exit("ERROR: user 'admin' not found\n");
}

$sheets = array(
	'MANGO' => array(
		'product' => 'Mango (Tommy Atkins)', 'origin' => 'Brazil', 'doc' => 'SPEC-MANGO-07', 'issued' => '2026-11-02',
		'logistics' => array(
			'Pack size' => '12 units per carton',
			'Minimum order quantity (MOQ)' => '48 units',
			'Lead time' => '3 working days',
			'Cartons per pallet' => '120',
		),
		'data' => array(
			'Average unit weight' => '350 g',
			'Carton gross weight' => '4.4 kg',
			'Storage temperature' => '8-12 °C',
			'Minimum shelf life on delivery' => '10 days',
		),
	),
	'CHERRY' => array(
		'product' => 'Cherry (Kordia)', 'origin' => 'Poland', 'doc' => 'SPEC-CHERRY-03', 'issued' => '2026-10-14',
		'logistics' => array(
			'Pack size' => '5 units per tray',
			'Minimum order quantity (MOQ)' => '25 units',
			'Lead time' => '2 working days',
			'Trays per pallet' => '200',
		),
		'data' => array(
			'Average unit weight' => '8 g',
			'Tray gross weight' => '0.6 kg',
			'Storage temperature' => '0-2 °C',
			'Minimum shelf life on delivery' => '4 days',
		),
	),
	'GRAPES' => array(
		'product' => 'Grapes (Red Globe)', 'origin' => 'Italy', 'doc' => 'SPEC-GRAPES-02', 'issued' => '2026-09-21',
		'logistics' => array(
			'Pack size' => '8 units per crate',
			'Minimum order quantity (MOQ)' => '32 units',
			'Lead time' => '4 working days',
			'Crates per pallet' => '96',
		),
		'data' => array(
			'Average unit weight' => '500 g',
			'Crate gross weight' => '4.3 kg',
			'Storage temperature' => '0-1 °C',
			'Minimum shelf life on delivery' => '12 days',
		),
	),
);

function section($pdf, $title, $rows)
{
	$pdf->SetFont('helvetica', 'B', 15);
	$pdf->Cell(0, 11, $title, 0, 1);
	foreach ($rows as $label => $value) {
		$pdf->SetFont('helvetica', '', 14);
		$pdf->Cell(105, 9, $label.':', 'B', 0);
		$pdf->SetFont('helvetica', 'B', 14);
		$pdf->Cell(0, 9, $value, 'B', 1);
	}
	$pdf->Ln(6);
}

foreach ($sheets as $ref => $s) {
	$product = new Product($db);
	if ($product->fetch(0, $ref) <= 0) {
		exit("ERROR: product $ref not found\n");
	}
	$dir = $conf->product->multidir_output[$conf->entity].'/'.get_exdir(0, 0, 0, 1, $product, 'product');
	$file = $ref.'-spec-sheet.pdf';
	if (file_exists($dir.'/'.$file)) {
		exit("ERROR: $dir/$file already exists\n");
	}
	dol_mkdir($dir);

	$pdf = pdf_getInstance('A4');
	$pdf->SetPrintHeader(false);
	$pdf->SetPrintFooter(false);
	$pdf->SetMargins(20, 20, 20);
	$pdf->AddPage();
	$pdf->SetFont('helvetica', 'B', 20);
	$pdf->Cell(0, 11, 'FreshLine Imports Sp. z o.o.', 0, 1, 'C');
	$pdf->SetFont('helvetica', '', 16);
	$pdf->Cell(0, 9, 'Product Specification Sheet', 0, 1, 'C');
	$pdf->Ln(8);
	section($pdf, 'PRODUCT', array('Product' => $s['product'], 'Internal ref' => $ref, 'Origin' => $s['origin'], 'Class' => 'I'));
	section($pdf, 'LOGISTICS', $s['logistics']);
	section($pdf, 'PRODUCT DATA', $s['data']);
	$pdf->SetFont('helvetica', 'I', 12);
	$pdf->Cell(0, 8, 'Prices are not part of this document. See the current price list.', 0, 1);
	$pdf->Cell(0, 8, 'Document '.$s['doc'].', issued '.$s['issued'], 0, 1);
	$pdf->Output($dir.'/'.$file, 'F');

	if (addFileIntoDatabaseIndex($dir, $file, '', 'uploaded', 0, $product) <= 0) {
		exit("ERROR: index of $file\n");
	}
	echo "$dir/$file\n";
}
