# Digital archive migration notes

Project: Community photo archive transfer

## Terms used by the migration team

Each batch moves image files, captions, and rights notes from the old catalog into the new archive. A **handoff** is the point when the migration operator gives a batch to the rights reviewer; the reviewer records acceptance or returns the batch with a reason.

In this project, **DQI** means **Digitization Queue Item**: one package of scans and metadata awaiting import. Operators also call a DQI a **scan packet**. The queue ID stays with the package through import, while image filenames and catalog IDs are preserved as separate fields.

An **OCR exception** is a page whose optical character recognition text needs human correction before full-text search. It can still be imported as an image, but the exception must remain visible in the batch notes.

## Example entry

DQI ARC-118 contains 24 TIFF images and their caption sheet. The OCR exception on page 7 was corrected before handoff to the rights reviewer. The reviewer returned the batch once because two captions lacked rights notes.
