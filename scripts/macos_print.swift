import AppKit
import PDFKit

public typealias RenderPrintVariant = @convention(c) (Int32) -> Bool

private final class PrintPreview: NSObject {
    let content = NSStackView()
    let preview = PDFView()
    let previousButton = NSButton()
    let nextButton = NSButton()
    let counter = NSTextField(labelWithString: "")
    let layer = NSPopUpButton()
    let mirror = NSButton()
    let outline = NSButton()
    let info: NSPrintInfo
    let actualSize: Bool
    let directory: URL
    let render: RenderPrintVariant
    var document: PDFDocument
    var flags: Int32
    var index = 0
    var paper: NSSize = .zero
    var imageable: NSRect = .zero
    var scaling: CGFloat = 0
    weak var printWindow: NSWindow?
    var originalView: NSView?
    var originalFrame: NSRect = .zero
    var originalAutoresizing = true
    var originalMask: NSWindow.StyleMask = []
    var originalMinSize: NSSize = .zero
    var originalMaxSize: NSSize = .zero

    init(document: PDFDocument, directory: URL, flags: Int32, actualSize: Bool,
         info: NSPrintInfo, labels: [String: String], render: @escaping RenderPrintVariant) {
        self.document = document
        self.directory = directory
        self.flags = flags
        self.actualSize = actualSize
        self.info = info
        self.render = render
        super.init()

        func label(_ text: String) -> String { labels[text] ?? text }
        preview.displayMode = .singlePage
        preview.autoScales = true
        preview.minScaleFactor = 0.1
        preview.maxScaleFactor = 8
        preview.backgroundColor = .underPageBackgroundColor
        preview.displaysPageBreaks = true
        preview.pageBreakMargins = NSEdgeInsets(top: 14, left: 14, bottom: 14, right: 14)
        preview.setAccessibilityLabel(label("Print Preview"))

        func configure(_ button: NSButton, symbol: String, title: String, action: Selector) {
            button.image = NSImage(systemSymbolName: symbol, accessibilityDescription: label(title))
            button.setAccessibilityLabel(label(title))
            button.toolTip = label(title)
            button.target = self
            button.action = action
            button.bezelStyle = .rounded
        }

        configure(previousButton, symbol: "chevron.left", title: "Previous Page", action: #selector(previous))
        configure(nextButton, symbol: "chevron.right", title: "Next Page", action: #selector(next))
        let fit = NSButton(title: label("Fit Page"), target: self, action: #selector(fitPage))
        let zoomOut = NSButton()
        let zoomIn = NSButton()
        configure(zoomOut, symbol: "minus", title: "Zoom Out", action: #selector(decreaseZoom))
        configure(zoomIn, symbol: "plus", title: "Zoom In", action: #selector(increaseZoom))
        counter.font = .monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)
        let spacer = NSView()
        spacer.setContentHuggingPriority(.defaultLow, for: .horizontal)
        let navigation = NSStackView(views: [previousButton, counter, nextButton, spacer, zoomOut, fit, zoomIn])
        navigation.alignment = .centerY
        navigation.spacing = 6
        navigation.edgeInsets = NSEdgeInsets(top: 8, left: 12, bottom: 8, right: 12)

        content.addArrangedSubview(navigation)
        content.orientation = .vertical
        content.alignment = .width
        content.spacing = 0
        if actualSize {
            layer.addItems(withTitles: ["F.Cu", "B.Cu"])
            layer.setAccessibilityLabel(label("Copper layer"))
            layer.target = self
            layer.action = #selector(changeCopper)
            mirror.setButtonType(.switch)
            mirror.title = label("Mirror horizontally")
            mirror.target = self
            mirror.action = #selector(changeCopper)
            outline.setButtonType(.switch)
            outline.title = label("Include board outline")
            outline.target = self
            outline.action = #selector(changeCopper)
            syncCopperControls()
            let options = NSStackView(views: [layer, mirror, outline])
            options.alignment = .centerY
            options.spacing = 12
            options.edgeInsets = NSEdgeInsets(top: 2, left: 12, bottom: 8, right: 12)
            content.addArrangedSubview(options)
        }
        preview.setContentHuggingPriority(.defaultLow, for: .vertical)
        preview.setContentCompressionResistancePriority(.defaultLow, for: .vertical)
        content.addArrangedSubview(preview)
    }

    func attach(to parent: NSWindow) {
        guard let screen = parent.screen ?? NSScreen.main,
              let native = parent.contentView else { return }
        let available = screen.visibleFrame.insetBy(dx: 12, dy: 12)
        originalFrame = parent.frame
        originalView = native
        originalMask = parent.styleMask
        originalMinSize = parent.minSize
        originalMaxSize = parent.maxSize
        let leftWidth = native.bounds.width
        let width = min(available.width, leftWidth + 760)
        let height = min(available.height, max(680, parent.frame.height))
        let divider = NSBox()
        divider.boxType = .separator
        let split = NSView()
        split.autoresizingMask = [.width, .height]
        originalAutoresizing = native.translatesAutoresizingMaskIntoConstraints
        parent.contentView = split
        for view in [native, divider, content] {
            view.translatesAutoresizingMaskIntoConstraints = false
            split.addSubview(view)
        }
        let nativeWidth = native.widthAnchor.constraint(equalToConstant: leftWidth)
        nativeWidth.identifier = "NODALABPrintWidth"
        NSLayoutConstraint.activate([
            native.leadingAnchor.constraint(equalTo: split.leadingAnchor),
            nativeWidth,
            divider.leadingAnchor.constraint(equalTo: native.trailingAnchor),
            divider.widthAnchor.constraint(equalToConstant: 1),
            content.leadingAnchor.constraint(equalTo: divider.trailingAnchor),
            content.trailingAnchor.constraint(equalTo: split.trailingAnchor),
        ] + [native, divider, content].flatMap { view in
            [view.topAnchor.constraint(equalTo: split.topAnchor),
             view.bottomAnchor.constraint(equalTo: split.bottomAnchor)]
        })
        parent.styleMask.insert(.resizable)
        parent.maxSize = available.size
        parent.minSize = NSSize(width: min(width, leftWidth + 360),
                                height: min(height, originalMinSize.height))
        parent.setFrame(NSRect(x: available.midX - width / 2, y: available.midY - height / 2,
                               width: width, height: height), display: true)
        printWindow = parent
        split.layoutSubtreeIfNeeded()
        refresh(force: true)
    }

    func detach() {
        guard let parent = printWindow, let native = originalView else { return }
        NSLayoutConstraint.deactivate(native.constraints.filter { $0.identifier == "NODALABPrintWidth" })
        native.removeFromSuperview()
        content.removeFromSuperview()
        native.translatesAutoresizingMaskIntoConstraints = originalAutoresizing
        parent.contentView = native
        parent.styleMask = originalMask
        parent.minSize = originalMinSize
        parent.maxSize = originalMaxSize
        parent.setFrame(originalFrame, display: false)
    }

    func refresh(force: Bool = false) {
        let newPaper = info.paperSize
        let newImageable = info.imageablePageBounds
        let newScaling = actualSize ? 1 : info.scalingFactor
        guard newPaper.width > 0, newPaper.height > 0,
              force || newPaper != paper || newImageable != imageable || newScaling != scaling else { return }
        guard let source = document.page(at: index)?.pageRef else { return }
        paper = newPaper
        imageable = newImageable
        scaling = newScaling
        var media = NSRect(origin: .zero, size: paper)
        let data = NSMutableData()
        guard let consumer = CGDataConsumer(data: data),
              let context = CGContext(consumer: consumer, mediaBox: &media, nil) else { return }
        let pageBounds = source.getBoxRect(.mediaBox)
        let printable = imageable.isEmpty ? media : imageable
        let fit = actualSize ? 1 : min(1, printable.width / pageBounds.width,
                                       printable.height / pageBounds.height)
        let scale = fit * scaling
        context.beginPDFPage(nil)
        context.clip(to: printable)
        context.translateBy(x: printable.midX - pageBounds.midX * scale,
                            y: printable.midY - pageBounds.midY * scale)
        context.scaleBy(x: scale, y: scale)
        context.drawPDFPage(source)
        context.endPDFPage()
        context.closePDF()

        let fitPage = preview.autoScales
        let currentZoom = preview.scaleFactor
        preview.document = PDFDocument(data: data as Data)
        if fitPage {
            fitPageToWindow()
        } else {
            preview.scaleFactor = currentZoom
        }
        counter.stringValue = "\(index + 1) / \(document.pageCount)"
        previousButton.isEnabled = index > 0
        nextButton.isEnabled = index + 1 < document.pageCount
    }

    @objc private func previous() {
        if index > 0 { index -= 1; refresh(force: true) }
    }

    @objc private func next() {
        if index + 1 < document.pageCount { index += 1; refresh(force: true) }
    }

    @objc private func fitPage() { fitPageToWindow() }

    private func fitPageToWindow() {
        preview.layoutSubtreeIfNeeded()
        preview.autoScales = true
        preview.scaleFactor = preview.scaleFactorForSizeToFit
        preview.autoScales = true
    }
    @objc private func decreaseZoom() { zoom(by: 0.8) }
    @objc private func increaseZoom() { zoom(by: 1.25) }

    private func zoom(by factor: CGFloat) {
        let next = preview.scaleFactor * factor
        preview.autoScales = false
        preview.scaleFactor = min(preview.maxScaleFactor, max(preview.minScaleFactor, next))
    }

    private func syncCopperControls() {
        layer.selectItem(at: Int(flags & 1))
        mirror.state = flags & 2 == 0 ? .off : .on
        outline.state = flags & 4 == 0 ? .off : .on
    }

    @objc private func changeCopper() {
        let selection = Int32(layer.indexOfSelectedItem)
            | (mirror.state == .on ? 2 : 0) | (outline.state == .on ? 4 : 0)
        guard render(selection),
              let pdf = PDFDocument(url: directory.appendingPathComponent("\(selection).pdf")) else {
            syncCopperControls()
            NSSound.beep()
            return
        }
        flags = selection
        document = pdf
        refresh(force: true)
    }
}

@_cdecl("nodalab_print_pdf")
public func printPDF(
    _ path: UnsafePointer<CChar>,
    _ title: UnsafePointer<CChar>,
    _ paperWidth: Double,
    _ paperHeight: Double,
    _ actualSize: Bool,
    _ flags: Int32,
    _ labelsJSON: UnsafePointer<CChar>,
    _ render: RenderPrintVariant
) -> Bool {
    let directory = URL(fileURLWithPath: String(cString: path), isDirectory: true)
    guard Thread.isMainThread,
          let document = PDFDocument(url: directory.appendingPathComponent("\(flags).pdf")),
          document.pageCount > 0 else { return false }
    let labels = (try? JSONDecoder().decode([String: String].self,
                   from: Data(String(cString: labelsJSON).utf8))) ?? [:]

    let info = NSPrintInfo.shared.copy() as! NSPrintInfo
    info.dictionary()[NSPrintInfo.AttributeKey.allPages] = true
    info.dictionary()[NSPrintInfo.AttributeKey.firstPage] = 1
    info.dictionary()[NSPrintInfo.AttributeKey.lastPage] = document.pageCount
    info.paperSize = NSSize(width: min(paperWidth, paperHeight),
                            height: max(paperWidth, paperHeight))
    info.orientation = paperWidth > paperHeight ? .landscape : .portrait
    info.scalingFactor = 1
    info.topMargin = 0
    info.bottomMargin = 0
    info.leftMargin = 0
    info.rightMargin = 0
    info.isHorizontallyCentered = true
    info.isVerticallyCentered = true
    let panel = NSPrintPanel()
    panel.options = [.showsCopies, .showsPaperSize, .showsOrientation]
    if document.pageCount > 1 { panel.options.insert(.showsPageRange) }
    if !actualSize { panel.options.insert(.showsScaling) }

    let preview = PrintPreview(document: document, directory: directory, flags: flags,
                               actualSize: actualSize, info: info, labels: labels, render: render)
    let existing = Set(NSApp.windows.map(ObjectIdentifier.init))
    let timer = Timer(timeInterval: 0.12, repeats: true) { _ in
        if preview.printWindow == nil, let parent = NSApp.modalWindow,
           !existing.contains(ObjectIdentifier(parent)) {
            preview.attach(to: parent)
        }
        preview.refresh()
    }
    RunLoop.main.add(timer, forMode: .modalPanel)
    let response = panel.runModal(with: info)
    timer.invalidate()
    preview.detach()
    guard response == NSApplication.ModalResponse.OK.rawValue else { return true }
    guard let operation = preview.document.printOperation(
        for: info, scalingMode: actualSize ? .pageScaleNone : .pageScaleDownToFit,
        autoRotate: false
    ) else { return false }
    operation.jobTitle = String(cString: title)
    operation.showsPrintPanel = false
    return operation.run()
}
