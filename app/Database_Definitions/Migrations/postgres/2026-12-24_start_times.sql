-- Start times for events (Tududi 503): when an event starts on its StartDate, on the store's own clock.
-- NULL is an event with only a date.
ALTER TABLE Tournaments ADD COLUMN StartTime time(0);
